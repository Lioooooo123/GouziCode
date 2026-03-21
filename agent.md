# Agent MVP 说明

这份文档说明当前仓库里的 `agent/` 已经做到了什么、它现在的定位是什么，以及下一步最值得继续补强的方向。

当前产品主叙事应收敛为：

**一个会记住你、陪你复盘、帮你接住情绪的本地 AI 伙伴。**

仓库里仍然保留了一些偏 agent runtime 的工程能力，但这些能力当前更适合作为底层实现细节，而不是产品主卖点。

## 1. 当前这版已经是什么

当前的 `agent/` 已经不再只是“带 provider 抽象的最小 agent 内核”。

它现在已经是一版 **Claude Code 风格的单主 agent CLI v1**，具备下面这些关键能力：

- 单主 agent 持续会话
- 多 provider 统一抽象
- 持久任务系统
- 后台任务
- 上下文压缩
- subagent
- worktree 隔离
- CLI 内联审批

它还不是完整的多 agent harness 平台，但已经不是早期脚手架了。

## 2. 这一版已经实现了什么

### 2.1 统一的 provider 层

位置：

- `agent/providers/base.py`
- `agent/providers/factory.py`
- `agent/providers/gemini_provider.py`
- `agent/providers/anthropic_provider.py`
- `agent/providers/openai_provider.py`

这一层现在做的事情是：

- 封装不同模型供应商的 API 差异
- 对上统一返回标准化 turn 结果
- 对下分别适配 Gemini、Anthropic、OpenAI

当前支持：

- `AGENT_PROVIDER=gemini`
- `AGENT_PROVIDER=anthropic`
- `AGENT_PROVIDER=openai`

统一抽象后的返回结构现在至少包含：

- `blocks`
- `stop_reason`
- `usage`

这让 runtime 不需要知道底层是哪家模型，只处理统一消息与工具调用。

### 2.2 统一的数据模型

位置：

- `agent/models.py`

当前定义的核心数据结构包括：

- `AgentMessage`
- `TextBlock`
- `ToolCallBlock`
- `ToolResultBlock`
- `ToolSpec`
- `Usage`
- `ProviderTurn`

这个抽象层的意义是：

- 让 runtime 不直接依赖某家 provider 的原生响应
- 让 compact、subagent、tool continuation 都能共用同一套结构
- 后续继续补 streaming 或新 provider 时改动更集中

### 2.3 统一 runtime / session

位置：

- `agent/runtime.py`
- `agent/loop.py`

这一层已经不再只是最小 loop，而是一个 session 驱动的主循环。

当前已经具备：

1. 接收用户输入
2. 注入后台任务通知
3. 做 micro compact
4. 超阈值时自动压缩上下文
5. 调 provider 拿到标准化 turn
6. 执行工具调用
7. 把工具结果回灌给模型
8. 必要时触发 manual compact
9. 支持 fresh context subagent

也就是说，这一版已经从“最小 tool loop”变成了“能支撑长任务的 session runtime”。

### 2.4 工具层 + 审批策略

位置：

- `agent/tools/registry.py`
- `agent/tools/handlers.py`
- `agent/tools/approval.py`

工具层现在已经从简单注册表升级成“工具定义 + 执行策略”两层结构。

当前工具已经覆盖：

- 基础文件与命令：`bash` / `read_file` / `write_file` / `edit_file`
- 陪伴记忆：`memory_save` / `memory_recall` / `memory_list` / `memory_delete`
- 日记：`journal_write` / `journal_read` / `journal_list`
- 心情：`mood_log` / `mood_trend`
- 关系理解：`soul_read` / `soul_update`

当前工具层已经支持：

- 工作区边界限制
- 危险命令拦截
- 动态审批策略
- CLI 内联审批回调
- 用户拒绝后把结果回灌模型

审批策略目前是混合模式：

- 只读操作默认放行
- 写文件、非只读命令、会修改用户数据的工具需要审批
- 明显破坏性命令直接拒绝

### 2.5 持久任务系统

位置：

- `agent/tasks.py`

当前任务系统已经落盘到：

- `.tasks/`

每个任务当前包含：

- `id`
- `subject`
- `description`
- `status`
- `owner`
- `blockedBy`
- `blocks`
- `worktree`
- `created_at`
- `updated_at`

这意味着：

- 任务不再是内存态
- 上下文压缩后任务仍然存在
- 后续接 team / autonomous 时有可复用的控制平面

### 2.6 后台任务

位置：

- `agent/background.py`

当前已经支持：

- `background_run`
- `check_background`
- 通知队列回灌主会话

它的作用是：

- 慢命令可以在后台跑
- 主 agent 不必一直阻塞等待
- 后续轮次会自动收到结果

当前限制是：

- 后台任务只在当前 CLI 进程内可见
- 重启后不会恢复旧后台任务

### 2.7 上下文压缩

位置：

- `agent/runtime.py`

当前已经实现三层上下文治理：

- `micro compact`
- `auto compact`
- `manual compact`

同时会把完整历史落盘到：

- `.transcripts/`

这让它已经具备了长会话的基础能力，不再只是简单把消息一直往内存里堆。

### 2.8 Subagent

位置：

- `agent/runtime.py`
- `agent/tools.py`

当前已经支持通过 `task` 工具起 fresh context 子 agent。

当前子 agent 的行为是：

- 共享同一个文件系统
- 不共享父会话历史
- 只返回 summary-only 结果
- 不允许递归再开子 agent

这已经能明显减少复杂探索任务对主上下文的污染。

### 2.9 Worktree 隔离

位置：

- `agent/worktree.py`

当前 worktree 状态落盘到：

- `.worktrees/index.json`
- `.worktrees/events.jsonl`

已经支持：

- `worktree_create`
- `worktree_run`
- `worktree_list`
- `worktree_keep`
- `worktree_remove`
- `worktree_events`

设计上已经是：

- 任务是 control plane
- worktree 是 execution plane
- 二者通过 `task_id` 绑定

这意味着高风险任务和并行任务已经有了目录级隔离能力。

### 2.10 CLI 入口

位置：

- `agent/cli.py`

当前 CLI 已经支持：

- REPL 交互
- `--workdir`
- `--show-tools`
- 内联审批提示
- slash commands

当前 slash commands 包括：

- `/help`
- `/tasks`
- `/bg`
- `/worktrees`
- `/compact`
- `/model`
- `/status`
- `/clear`
- `/quit`

运行方式：

```bash
python3 -m agent --show-tools
# 或
./Gouzi --show-tools
```

## 3. 当前这版为什么这样做

这版依然没有直接一步跳到 `s09-s12` 的完整多 agent harness，而是先把“单主 agent 真能稳定干活”这条主线打通。

原因是：

### 3.1 先把单 agent 的持续工作能力做扎实

如果只有 provider 抽象和基础工具，agent 只能做短任务。  
而一旦补上：

- 持久任务
- 后台执行
- compact
- subagent
- worktree

它就开始具备处理真实仓库任务的能力。

### 3.2 先做 Claude Code 最核心的那条路径

Claude Code 最有价值的部分，不是“很多 agent”，而是：

- 一个强主 agent
- 一套好工具
- 可持续推进任务的 runtime
- 上下文治理
- 需要时再隔离执行环境

所以当前这一版优先把这条路径走通，而不是过早堆 team / protocol / autonomous。

## 4. 当前仍然明显缺什么

虽然这版已经比最初设想前进很多，但它仍然有明显边界。

### 4.1 还没有 skill loading

当前还没有：

- `skills/` 元信息扫描
- `load_skill`
- 按需知识注入

所以知识能力还没有外置成显式技能系统。

### 4.2 还没有流式输出

当前 provider 与 CLI 仍然是同步 turn 风格，没有：

- token 级 streaming
- 更细粒度的中间输出展示

所以交互体验还不像成熟 CLI 那样顺滑。

### 4.3 还没有更细的审批策略

现在已经有审批，但还比较基础，没有：

- 更强的命令分类
- 更细的 path 级写权限策略
- 更丰富的审批 UI

### 4.4 还没有跨进程恢复后台任务

后台任务现在仍然是 session 级能力，不是进程外持久化能力。

### 4.5 还没有多 agent 团队层

当前还没有：

- persistent teammate
- inbox
- shutdown / plan approval protocol
- auto-claim
- autonomous loop

也就是说，它现在仍然是单主 agent CLI，不是多 agent harness 平台。

## 5. 下一步最值得继续升级的方向

如果继续迭代，我建议按下面顺序补强。

### 第一优先级：skill loading

建议先做：

- `skills/` 扫描
- `load_skill`
- 技能描述与按需注入

原因：

- 这是当前能力图里最明显的缺口
- 它能让 agent 更接近真实 coding agent 的知识使用方式

### 第二优先级：更好的 CLI 体验

建议随后做：

- 更清楚的工具事件展示
- 流式输出
- 更细的 slash commands
- 更好的审批展示

原因：

- 当前能力已经够用
- 下一步最能提升“可用感”的是交互体验

### 第三优先级：更细的权限与恢复能力

建议再做：

- 更强的审批策略
- 更细的 bash 分类
- path 级写权限
- 跨进程后台任务恢复

原因：

- 现在已经有基础安全边界
- 下一步要提升的是稳健性和恢复性

### 第四优先级：team / protocol / autonomous

这一层建议在单主 agent 主干更稳定后再做：

- teammate manager
- inbox
- request-response protocol
- auto-claim

原因：

- 多 agent 是复杂度大跳跃
- 当前已经有任务系统和 worktree，可以作为未来团队层的底座

## 6. 当前这版的定位

一句话总结当前版本：

**它已经是一个可用的、Claude Code 风格的单主 coding agent CLI，但还不是完整的多 agent harness 平台。**

它当前最重要的成果不是“功能全都做完了”，而是：

- 主干已经跑通
- provider 已经统一
- runtime 已经能支撑长任务
- 持久任务和 worktree 已经接上
- 扩展到 skill / team / protocol 的路径已经比较清楚

这意味着后面的升级，会更像“在一个稳定主干上继续加能力”，而不是反复推倒重来。
