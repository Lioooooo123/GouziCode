# Gouzi CLI

`agent/` 现在的核心定位是：

> 一个会记住你、陪你复盘、帮你接住情绪的本地中文 AI 伙伴。

它不是通用代码代理，也不是追求“什么都能做”的平台。当前版本围绕“聊天陪伴 + 长期记忆 + 日记 + 心情追踪 + 场景模式”这条主线工作，目标是成为你会反复打开的日常入口。

如果你想快速理解当前版本，可以把它看成：

> 一个会聊天、会记住重要的人和事、会陪你写日记、会追踪心情，还能在不同情境下切换陪伴方式的本地命令行 AI。

## 适合什么时候打开

- 想找个稳定的对象说说今天怎么样
- 睡前想复盘一天，但不想自己整理
- 情绪低落、脑子很乱，只想先被接住
- 想把一段经历沉淀成日记，留给以后的自己
- 想看看最近的情绪变化和反复出现的话题

## 当前能力

### 1. 多 provider

当前支持：

- `gemini`
- `anthropic`
- `openai`

provider 层做了统一抽象，主会话逻辑不需要关心底层 SDK 差异。

### 2. 单会话 CLI

入口：

```bash
python3 -m agent
```

或者：

```bash
./Gouzi
```

这是一个持续会话式 REPL，适合日常聊天、记录、陪伴和整理情绪。

### 3. 长期记忆

会把信息落盘到：

- `.memory/gouzi.db`

支持的记忆分类：

- `profile`
- `people`
- `milestones`
- `preferences`
- `topics`

模型可以保存、回忆、列出和删除记忆；CLI 里也可以通过 `/memory` 和 `/forget <分类>` 查看或清空分类记忆。

### 4. 日记

日记会按天写入：

- `.journal/YYYY-MM-DD.md`

支持整理、读取和列出最近几天的日记。

### 5. 心情追踪

心情记录保存在：

- `.mood/log.json`

支持记录情绪、查看今天的情绪，以及查看最近几天的趋势。

### 6. 灵魂档案

灵魂档案保存在：

- `.soul/SOUL.md`

这是给“狗子”记录长期关系理解的持久化文件。更新前会自动备份到：

- `.soul/history/`

### 7. 场景模式

当前内置模式：

- `倾听`
- `解压`
- `复盘`
- `鼓励`
- `深夜`
- `日记`

模式文件位于：

- `skills/*/SKILL.md`

通过 `/mode <名称>` 激活，激活后会作为会话基础指令持续生效。

此外，你也可以直接输入这些自然语言入口：

- `今天怎么样`
- `睡前复盘`
- `低落陪伴`

不需要先记命令，也能直接开始。

### 8. 上下文压缩

支持：

- 自动压缩
- 手动 `/compact`
- 历史转存

压缩前的完整会话会保存到：

- `.transcripts/`

### 9. 通用 agent 基础工具

除了陪伴相关能力，当前也补齐了 4 个通用 agent 基础工具：

- `read_file`：读取工作区内文件，可按行范围查看
- `write_file`：写入或追加工作区内文件
- `edit_file`：按精确文本匹配做局部替换
- `bash`：在工作区内执行 shell 命令

这些工具主要作为底层能力存在，方便 Gouzi 在需要时查看文件、整理内容或执行简单命令；默认仍以陪伴主线为先。

## CLI 命令

当前实际支持的命令如下：

- `/help`
- `/mood`
- `/journal`
- `/memory`
- `/forget <分类>`
- `/mode <模式>`
- `/soul`
- `/soul reset`
- `/model [名称]`
- `/models`
- `/login <provider>`
- `/logout <provider>`
- `/status`
- `/compact`
- `/clear`
- `/quit`

## 审批策略

当前 CLI 会对部分会写用户数据的工具进行确认：

- `write_file`
- `edit_file`
- 非只读 `bash`
- `memory_delete`
- `journal_write`
- `soul_update`

其中：

- `read_file` 默认直接执行
- 只读 `bash` 命令默认直接执行
- 写文件和非只读命令会进入审批
- 明显危险的命令会被直接拒绝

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
python3 -m agent --show-tools
```

如果你不想打印工具事件，也可以直接：

```bash
python3 -m agent
```

或者使用仓库根目录脚本：

```bash
./Gouzi --show-tools
```

## 适合的使用场景

这版比较适合：

- 每天随手聊几句，慢慢建立连续关系
- 情绪有波动时找一个稳定、低压力的入口
- 把心情、日记和重要记忆留在本地
- 睡前做轻量复盘，给一天收尾
- 用不同模式匹配不同状态，而不是每次从零开始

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

`agent` 当前的定位已经比较明确：

- 它不是教学样例 `agents/s01-s12` 的简单复制
- 它也还不是完整的多 agent harness 平台
- 它是一版已经能做真实仓库任务的单主 agent CLI 内核

如果后面继续升级，最自然的方向会是：

- 更好的 CLI 输出体验
- 更细的审批策略
- 更强的 provider 兼容与流式输出
- team / protocol / autonomous 这些多 agent 能力
