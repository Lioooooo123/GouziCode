# MVP Agent

`mvp_agent/` 现在已经不是一个只有 provider 抽象的最小 demo 了，而是一版可以实际跑起来、能持续处理多步任务的单主 agent CLI。

它的目标不是一次性复刻完整 Claude Code，而是先把最关键的几层能力做扎实：

- 模型可切换
- 工具调用闭环稳定
- 长任务可以持续推进
- 上下文不会很快爆掉
- 危险操作有审批
- 高风险改动可以放进独立 worktree

如果你想要一句话总结当前版本：

> 这是一个“Claude Code 风格”的单主 agent CLI v1，已经能做真实仓库任务，但还不是多 agent 平台。

## 现在可以干嘛

当前这版已经支持下面这些能力。

### 1. 多 provider

统一的 provider 抽象已经接好，当前支持：

- `gemini`
- `anthropic`
- `openai`

主循环不需要关心底层是哪一家模型，只和统一的消息结构、工具结构打交道。

### 2. 单主 agent 会话

当前主入口是一个 REPL CLI：

```bash
python3 -m mvp_agent --show-tools
```

也支持仓库内一键启动脚本：

```bash
./claude --show-tools
```

它会维护一条持续会话，适合这种场景：

- 让 agent 读代码库
- 让 agent 制定并跟踪多步任务
- 让 agent 调工具逐步完成工作
- 在一个较长的会话里持续推进同一个目标

### 3. 持久任务系统

当前 agent 不再只有内存里的 todo，而是有落盘任务板：

- 状态目录：`.tasks/`
- 工具：`task_create` / `task_get` / `task_update` / `task_list`

每个任务会保存：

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

这意味着即使上下文被压缩，任务状态仍然还在磁盘上，不会跟着会话一起消失。

### 4. 后台任务

当前支持把慢命令放到后台执行：

- `background_run`
- `check_background`

后台任务结果会在后续轮次自动注入回主会话，所以 agent 可以一边等长命令完成，一边继续做别的事。

注意：这版后台任务是“当前进程内”的能力，重启 CLI 后不会接管旧后台任务。

### 5. 上下文压缩

当前已经有三层上下文治理：

- `micro compact`：旧的工具结果会被简化成占位摘要
- `auto compact`：当估算 token 超阈值时，自动做摘要压缩
- `manual compact`：可以用工具或 `/compact` 手动压缩

完整历史会写到：

- `.transcripts/`

所以活跃上下文被压缩后，原始对话仍然有落盘记录。

### 6. Subagent

当前支持用 `task` 工具起一个 fresh context 的子 agent。

子 agent 的特点：

- 共享同一个文件系统
- 不共享主 agent 的对话历史
- 只把最后的摘要返回给父会话

这适合拿来做：

- 独立探索
- 大任务中的局部调查
- 避免主上下文被大量中间过程污染

当前限制：

- v1 不允许子 agent 再递归起子 agent

### 7. Worktree 隔离

当前已经支持把高风险或并行任务放到独立 worktree：

- 状态目录：`.worktrees/`
- 索引：`.worktrees/index.json`
- 事件流：`.worktrees/events.jsonl`

工具包括：

- `worktree_create`
- `worktree_run`
- `worktree_list`
- `worktree_keep`
- `worktree_remove`
- `worktree_events`

设计上是：

- 任务板管“做什么”
- worktree 管“在哪做”
- 两边通过 `task_id` 绑定

注意：只有当前工作目录本身在 git 仓库内时，worktree 功能才可用；非 git 目录会直接返回清晰错误。

### 8. 审批模型

这版已经有基础审批边界，不再是所有命令直接放行。

默认放行的典型操作：

- `read_file`
- `task_list`
- `task_get`
- `check_background`
- `worktree_list`
- `worktree_events`
- `compact`

默认需要审批的典型操作：

- `write_file`
- `edit_file`
- `background_run`
- `worktree_create`
- `worktree_remove`
- 非白名单 `bash`
- 非白名单 `worktree_run`

明确拦截的危险命令示例：

- `sudo`
- `rm -rf /`
- `shutdown`
- `reboot`

`bash` 不会无脑自动放行，目前只对白名单只读命令直接放行，例如：

- `pwd`
- `ls`
- `rg`
- `find`（不含 `-exec/-delete` 等写操作参数）
- `sed`（不含 `-i/--in-place`）
- `cat`
- `git status`
- `git diff`
- `git log`
- `git show`

## CLI 命令

当前 CLI 支持这些 slash commands：

- `/help`：查看命令帮助
- `/tasks`：查看持久任务板
- `/bg`：查看后台任务
- `/worktrees`：查看当前 worktree
- `/compact`：手动压缩当前会话
- `/model`：查看当前 provider 和 model
- `/status`：查看会话状态（消息数、模型、估算 token）
- `/clear`：清空终端页面
- `/quit`：退出 CLI

这些命令属于 CLI 自己的交互能力，不会暴露给模型作为工具。

## 当前工具集合

现在模型侧可以用到的工具大致分为五组：

### 基础文件与命令

- `bash`
- `read_file`
- `write_file`
- `edit_file`

### 任务系统

- `task_create`
- `task_get`
- `task_update`
- `task_list`

### 长任务

- `background_run`
- `check_background`
- `compact`

### 委派

- `task`

### worktree

- `worktree_create`
- `worktree_run`
- `worktree_list`
- `worktree_keep`
- `worktree_remove`
- `worktree_events`

## 目录状态文件

运行过程中，agent 可能会在工作区内创建这些目录：

```text
.tasks/
.transcripts/
.worktrees/
```

它们分别对应：

- `.tasks/`：持久任务状态
- `.transcripts/`：压缩前的完整对话归档
- `.worktrees/`：worktree 索引、事件流，以及 worktree 目录

## 环境变量

### Gemini

```env
AGENT_PROVIDER=gemini
GEMINI_API_KEY=your-key
MODEL_ID=gemini-3-flash-preview
```

### Anthropic

```env
AGENT_PROVIDER=anthropic
ANTHROPIC_API_KEY=your-key
MODEL_ID=claude-sonnet-4-6
```

### OpenAI

```env
AGENT_PROVIDER=openai
OPENAI_API_KEY=your-key
MODEL_ID=gpt-4.1
```

### 可选项

```env
ANTHROPIC_BASE_URL=https://your-compatible-endpoint
OPENAI_BASE_URL=https://your-compatible-endpoint
COMPACT_TOKEN_THRESHOLD=50000
```

## 安装与运行

先安装依赖：

```bash
pip install -r requirements.txt
```

然后准备 `.env`，再运行：

```bash
python3 -m mvp_agent --show-tools
```

如果你不想打印工具事件，也可以直接：

```bash
python3 -m mvp_agent
```

或者使用仓库根目录脚本：

```bash
./claude --show-tools
```

## 适合的使用场景

这版比较适合：

- 在一个代码仓库里做多步修改
- 让 agent 自己维护任务状态
- 跑一些会比较慢的命令
- 长会话里持续探索和编码
- 对高风险改动做 worktree 隔离

## 当前还没做的东西

这版还没有进入下面这些能力：

- persistent teammates
- team protocol
- autonomous agents
- TUI
- token 级流式输出
- 跨进程恢复后台任务

所以现在它仍然是：

- 单用户
- 单进程
- 单主 agent

## 小结

`mvp_agent` 当前的定位已经比较明确：

- 它不是教学样例 `agents/s01-s12` 的简单复制
- 它也还不是完整的多 agent harness 平台
- 它是一版已经能做真实仓库任务的单主 agent CLI 内核

如果后面继续升级，最自然的方向会是：

- 更好的 CLI 输出体验
- 更细的审批策略
- 更强的 provider 兼容与流式输出
- team / protocol / autonomous 这些多 agent 能力
