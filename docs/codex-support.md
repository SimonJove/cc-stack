# cc-stack 支持 Codex —— 设计（2026-08-23）

**2026-12-13 实现进度**　`feature/codex-support` 已接入 Codex 主会话和子任务。
下文保留 8 月的设计记录。实际用法见 [README](../README.md#codex-parent-and-codex-children)。

- 主会话显式调用 `cc-dispatch.sh wt-claude … --base <直接父分支> --agent codex`。
  沿用 `gwt-provider codex` 和 `CC_WT_PROVIDER=codex`，未引入独立的 `gwt-agent` 配置。
- 子任务通过 `cmux codex-teams` 启动，默认限制在工作区内写入，`plan` 只读。
  目录信任由用户确认。当前实现不修改 Codex 配置或注册全局 Codex 钩子。
- 看板和恢复通过 `cc-codex.py` 读取 cmux 的 Codex 会话记录。能确认线程时保存其 ID。
  记录缺失且无法唯一匹配时，恢复会打开空闲 Codex 标签，不会猜测最近使用的会话。
- 已用真实 cmux 验证 Codex 从 campaign 派发 Codex 子任务、回报父标签、看板状态变化和
  `gwt-done` 就绪标记。首次显示输入框时，cmux 可能还没写出线程 ID，派发器会短暂重试。
  线程恢复和嵌套派发由隔离 Git 仓库中的模拟 cmux 测试覆盖。

## 原设计

目标(用户 2026-08-22 拍板,四个驱动需求全要):

1. **限流兜底 / 换算力** —— claude 被限流时新子任务切到 codex;
2. **特长分工** —— 同一 campaign 下 codex / claude 混编并行;
3. **codex 当主控派发** —— 在 codex 会话里说"开个 worktree 做 X"也能派发;
4. **横向对比** —— 同一任务分别派给两个 agent 比结果。

即 **双向对等**:codex 既是派发方,也是子任务 agent;board / status / resume / 落地闸都要认它。

---

## 1. 现状分析:claude 到底焊死在哪

整个栈只有 **7 处**真与 Claude Code 耦合。其余(worktree 生命周期、board TSV、merge target
仲裁、opened-tabs 账本、close 权限模型、git pre-commit 落地闸)本来就是 agent 无关的。

| # | 缝 | 位置 | Claude 特有的东西 |
|---|---|---|---|
| 1 | 启动动词 | `cc-dispatch.sh:875-884` | `ccteam` / `cld <provider>` + `--session-id/--permission-mode/--model`,prompt 作 positional |
| 2 | 预授信 | `cc-trust.sh` | 写 `~/.claude.json` 的 `projects[dir].hasTrustDialogAccepted` |
| 3 | 屏幕探针 | `cc-dispatch.sh:958-980` | trust 对话框三句原文 + TUI 标记 `esc to interrupt` / `? for shortcuts` |
| 4 | cc-send 门卫 | `cc-dispatch.sh send` / `calibrate` | 输入行形态(claude 2.1.x 实测) |
| 5 | 状态边车 | `cc-hooks.sh status` | claude 的 `UserPromptSubmit` / `Stop` / `Notification` 三事件 |
| 6 | 派发触发器 | `cc-hooks.sh worktree` | claude 的 `PostToolUse(Bash)` hook JSON(`tool_input.command`) |
| 7 | 工作约定 | `install.sh:279` → `~/.claude/CLAUDE.md` | 只注入 claude 的全局规则文件 |
| (8) | 断线重建 | `cc-dispatch.sh resume` | 预铸 `--session-id <uuid>` 是 claude 独有能力 |

### 1.1 已实测的环境事实(2026-08-22,本机)

好消息 —— cmux 侧对等件已全部就位:

* `cmux codex-teams`(与 `claude-teams` 同形,参数透传给 codex);
* `cmux hooks setup --agent codex` / `cmux hooks codex install`(cmux 官方 codex 集成);
* PATH 上已有 `cmux-codex-wrapper` shim(`CMUX_CODEX_WRAPPER_SHIM`),即 cmux 内 `codex` 已被它接管;
* codex-cli **0.147.0** 已装(`/opt/homebrew/Caskroom/codex/0.147.0`);
* codex 有**原生 hook 系统**:事件 `PreToolUse / PermissionRequest / PostToolUse / PreCompact /
  PostCompact / SessionStart / SessionEnd / SubagentStart / SubagentStop`,handler 为
  `Command{command,timeout,async,statusMessage,additionalContextLimit}` + `matcher`,并有
  `HookStateToml{enabled,trusted_hash}` 持久信任 与 `--dangerously-bypass-hook-trust`;
* codex 另有独立的 `notify` 配置(外部程序,turn 结束被调用)——与 hooks 是两条路;
* trust:`projects.<path>.trust_level = "trusted"`(`ProjectConfig`/`ProjectTrustConfigToml`),
  对话框原文 `Do you trust the contents of this directory?`;
* 全局 `-c key=value` 覆盖任意配置项(TOML 值),可在启动行上用。

### 1.2 三个真实不对称(决定了架构形状)

1. **codex 没有 `--session-id` 预铸**。`codex resume` 只吃已存在的 session id / session name
   → 缝 8 需要一套完全不同的恢复解析器(见 §5)。
2. **codex 的 hook 事件里没有 `Stop` / `UserPromptSubmit` 对应物** → board 的 `idle` 语义要改由
   `notify` 供给,`blocked` 由 `PermissionRequest` 供给(见 §4)。
3. **权限是两轴**(`--sandbox` × `--ask-for-approval`),与 claude 的单轴 `--permission-mode`
   不是一一映射(见 §3)。

---

## 2. 架构:Agent 驱动表(方案 A)

抽出 `cc-agents/<name>.sh`,每个 agent 提供同一组约定;`cc-dispatch.sh` 等核心脚本 source 驱动后
**只调约定名,不留一行 agent 特有代码**。加第三个 agent = 加一个文件,核心零改。

被否掉的两个:
* **B 双轨硬分叉**(7 处各写 `case`)——与 README 明写的 "single source of truth" 相悖,
  第三个 agent 时组合爆炸;这个仓库已为"逻辑漂成两份"付过两次学费(retired 的 PreToolUse
  文本闸、close 闸)。
* **C 全委托 cmux** —— 维护面最轻,但 board 的 STATUS / resume 能否成立完全取决于 cmux,行为不可控。

但吸收 C 的便宜部分:**启动动词直接用 `cmux codex-teams`,不自己造**;status 走 codex 原生 hook
**直连 `cc-hooks.sh status`**(不经 cmux Feed —— 那是 cmux 的 UI,不是我们的 TSV)。

### 2.1 数据模型:agent 是 launch-args 里的一个 key,不是新 TSV 列

```
largs (board 第 8 字段) = uuid=…:agent=codex:provider=…:pm=…:csuuid=…:suuid=…:model=…
                                 └─ 新增,插在 model= 之前(model 恒末位,可含冒号)
```

* `_ccres_parse`(`cc-dispatch.sh:1530`)对不认识的 key **直接忽略** → 新 key 双向兼容;
* **老行没有 `agent=` → 判定为 claude**(历史行全是 claude,这是唯一安全默认);
* TSV 字段数不变(live 8 / archive 9)。`cc-hooks.sh status` 匹配 `$4`=dir、PARENT 回退读第 7
  字段等**所有按位读取者零改动**;
* `_ccres_parse` 加 `agent=*)` 分支 + 白名单 `claude|codex`,非法值 → 空 → 落回 claude
  (与现有 `provider` / `pm` 的"非法即安全默认"同构);
* `cc-board.sh` 渲染层新增 **AGENT 列**,值从 largs 现解析,**不动存储**;
* `provider=`(kimi/glm)保持 **claude 驱动的内部维度**,codex 行恒空。codex 将来若要 `--oss` /
  profile,那是 codex 驱动自己的字段,不占用 provider。

### 2.2 驱动契约

按稳定度分三层 —— 这就是"隔离 + 降级"在代码里的落点:

| 层 | 约定 | claude | codex | 失败时 |
|---|---|---|---|---|
| **公开面** | `cca_available` | `command -v claude` | `command -v codex` | 拒绝派发 + 人话报错,**绝不静默换成另一个 agent** |
| | `cca_launch_cmd` | `ccteam` / `cld <p>` | `cmux codex-teams` | — |
| | `cca_perm_flags <档>` | `--permission-mode <m>` | `--sandbox X --ask-for-approval Y` | 落回该 agent 的 auto 档 |
| | `cca_model_flag` | `--model m` | `--model m`(字符白名单各自定) | 丢弃该 flag(现状行为) |
| | `cca_prompt_argv <file>` | positional `"$(cat f)"` | 同形(`codex [OPTIONS] [PROMPT]` 已确认) | — |
| **半公开**<br>(TUI 形态) | `cca_tui_markers` | `esc to interrupt` / `? for shortcuts` | 待实测 P3 | 探针空转 24 轮后照常发送(现状行为) |
| | `cca_trust_phrases` | 现有三句 + `do you trust` 兜底 | `do you trust the contents of this directory` | 同上 |
| | `cca_composer_patterns` | 现有模式表 | 待实测 P3 | fail-open 裸 send(现状行为) |
| **私有面**<br>(各封一函数) | `cca_pretrust <dir>` | 写 `~/.claude.json` | **优先启动行 `-c projects."<dir>".trust_level="trusted"`(零文件写)**,不成再写 config.toml | 退回屏幕应答 |
| | `cca_session_flags <uuid>` | `--session-id <uuid>` | 空 + 声明"不支持预铸" | — |
| | `cca_resume_cmd <largs> <dir>` | `--resume <uuid>` | 见 §5 的降级阶梯 | 打印空 → 调用方降级 idle tab + 清单标 ⚠ |
| | `cca_rules_target` | `~/.claude/CLAUDE.md` | `~/.codex/AGENTS.md` | install.sh 跳过并明示 |
| | `cca_status_install` | 写 settings.json 三个 hook | 写 codex `[hooks]` + `notify` | 装不上 → STATUS 恒 `-`,派发不受影响 |

> **硬不变量**:任何一个私有面探针失败,**tab 照开、简报照送**。降级只影响可观测性
> (status 列、resume 精度),永不影响派发主路。

### 2.3 三条入口:两条复用,只新增一个 stdin 适配器

```
① claude 主会话 (hook)   CC_WT_AGENT=codex CC_WT_PROMPT='…' git worktree add …
                            └─ PostToolUse(Bash) → cc-hooks.sh worktree
                                  └─ 命令文本里多解析一个 key(与 CC_WT_PERMISSION_MODE 完全同构)

② codex 主会话 (hook)    codex PostToolUse hook → cc-hooks.sh worktree --from codex
                            └─【唯一新增解析面】stdin 适配器:codex hook JSON 归一成现有
                               {tool_input.command} 形状 → 之后走同一条路,零分叉

③ 显式 CLI(永远可用)     gwt-spawn <slug> "<prompt>" --base <b> [--agent codex]
                            └─ 不依赖任何 hook;② 装不上时这条就是 codex 的派发路径
                                  ▼
                        cc-dispatch.sh surface  ← 仍是唯一的开 tab 实现
```

**入口 ② 的定位要说死:hook 是加速器,不是必需品。** codex hook 有 `trusted_hash` 信任机制、
负载形态也可能随版本变;一旦不可用,codex 主会话仍可用入口 ③ 完整派发。这条让"codex 当主控"
这个需求不会被一个私有面卡死。

### 2.4 命名(避免动词打架)

| 动作 | 命令 | 说明 |
|---|---|---|
| 派发 | `gwt-spawn <slug> "<prompt>" --base <b> [--agent codex]` | `gwt-claude` 保留为别名,不破坏肌肉记忆;rules 文档改用新名 |
| 切全局默认 | `gwt-agent [claude\|codex]` | 无参=查看。写 `~/.config/cc-stack/agent`,与 `gwt-provider`/`launch` 同形同构;`CC_AGENT_FILE` 可覆盖供测试 |
| 单次覆盖 | `--agent codex` / `CC_WT_AGENT=codex` | hook 路径从命令文本解析,白名单外 → 全局默认 |

---

## 3. 权限映射

cc-stack 引入自己的**抽象权限档**词汇表,由驱动翻译:

| 抽象档 | 语义 | claude | codex |
|---|---|---|---|
| `plan` | 只读调查,改动前必须批 | `--permission-mode plan` | `--sandbox read-only --ask-for-approval on-request` |
| `auto`(默认) | worktree 内自由读写,越界才批 | `--permission-mode auto` | `--sandbox workspace-write --ask-for-approval on-request` |
| `edit` | 免确认编辑 | `--permission-mode acceptEdits` | `--sandbox workspace-write --ask-for-approval never` |
| `yolo` | 全放开 | `--permission-mode bypassPermissions` | `--dangerously-bypass-approvals-and-sandbox` |

**codex 默认档 = `auto` = `workspace-write` + `on-request`**(用户 2026-08-22 拍板)。

**兼容**:`CC_WT_PERMISSION_MODE` 现有六值(`plan auto acceptEdits bypassPermissions manual
dontAsk`)继续合法。largs 里 **`pm=` 存原样输入**,由驱动在使用时翻译 —— 老行 replay 完全不变。
claude 驱动接受"抽象档 ∪ claude 原生档";codex 驱动只认四个抽象档,遇到 claude 原生档
(`manual`/`dontAsk`)→ 落回 `auto` 并写一条 breadcrumb。

### 3.1 白送的一道防线,和它的头号风险

codex 的 `workspace-write` **从结构上禁止写 `--cd` 根以外的路径**。worktree 在
`.claude/worktrees/<name>`,主 checkout 的其他文件天然在沙箱外 —— 正好是 2026-08-21
「子任务用绝对路径写进主 checkout」事故的物理防线(该事故此前只有简报措辞在防)。

**但 linked worktree 的 `.git` 是一个文件,指向主仓 `.git/worktrees/<name>`,git 写操作要落到
主仓 `.git` 目录 —— 那在沙箱外。** codex 子任务能否正常 `git add` / `git commit` 是**必须先实测
的头号未知项(P1)**。若被拦,方案是启动时补 `--add-dir <主仓 .git 路径>`(由驱动计算,
`git rev-parse --git-common-dir`)。P1 的结果可能反过来改变默认档的选择。

---

## 4. 状态边车(缝 5)

| board 状态 | claude | codex 主路 | codex 备路 |
|---|---|---|---|
| `working` | `UserPromptSubmit` | `PreToolUse` / `PostToolUse` | `SessionStart` |
| `blocked` | `Notification`(permission) | `PermissionRequest` | — |
| `idle` | `Stop` | **无对应事件** → `notify` 程序(turn 结束) | `SessionEnd`(弱:只在会话结束) |

实现:codex 的 hook handler 命令 = `cc-hooks.sh status --from codex`,同样用一个 stdin 适配器把
codex 负载归一成现有形状(dir + state + ts,mkdir 锁与 TSV 写法不变)。安装由
`cca_status_install` 负责(写 `~/.codex/config.toml` 的 `[hooks]` 与 `notify`)。

风险与降级:
* `trusted_hash` 的自动化可行性是**私有面头号风险**(P5)。装不上 → STATUS 列恒 `-`,派发不受影响;
* **dir 从哪来**:codex hook 负载里是否带 cwd 未知(P5);备用是 hook 命令内取 `$PWD`
  (hook 以会话 cwd 运行)——需实测确认;
* `notify` 与 `hooks` 是两条独立配置,任一可用即可拿到部分状态;两条都不可用才恒 `-`。

---

## 5. 断线重建(缝 8):降级阶梯

codex 无预铸 session id,故按强度依次尝试,**每一级失败自动落到下一级**:

| 档 | 做法 | 代价 |
|---|---|---|
| **A** | `cmux hooks codex install` 后若 codex 会话进了 `~/.cmuxterm/claude-hook-sessions.json` → 复用现有 uuid→surface join 逻辑 | **零新代码**。待实测 P4 |
| **B** | 反查 `~/.codex/sessions/**` 的 rollout,按 canonical cwd 匹配取最新 → `codex resume <id>` | 私有面,封在 `_cx_find_session()` 一个函数里 |
| **C** | `codex resume --last`(依赖 codex 自己的 cwd 过滤) | 同一 worktree 开过两个会话会认错 → 仅当 B 失败时用,清单标 ⚠ |
| **D** | 开空白 codex tab,清单标 `reopen-idle` | 与现有 claude 的 `reopen-idle` 同构 |

**继承的硬不变量**:恢复必须用**板上记录的原样 canonical 路径**启动,不许重新解析 —— codex 同样
按路径字符串索引 trust 与 `AGENTS.md`,`/Users` 与 `/private` 差一个前缀就是另一个项目。

---

## 6. 工作约定分发(缝 7)与白送的部分

### 6.1 规则分发

* `claude-rules.md` → 拆成 `agent-rules.md`(agent 中立措辞:不说 "claude",说"子任务 agent"),
  外加两份薄的 agent 专属附录(claude 的 `EnterWorktree` 规则对 codex 无意义;codex 的沙箱/审批
  说明对 claude 无意义);
* `install.sh` 注入两个目标:`~/.claude/CLAUDE.md`(现有 marker 块机制不变)与
  `~/.codex/AGENTS.md`(同样的 begin/end marker);
* 简报里"运行 `~/.config/cc-stack/gwt-done`"这类绝对路径指令 agent 无关,原样保留。

### 6.2 完全不用改的部分(白送)

* **git pre-commit 落地闸** —— 不看命令文本、cwd 即真相,对 codex 完全生效,零改动;
* `gwt-done` / `gwt-merge` / `gwt-rm` / merge target 仲裁 —— 纯 git + 板,agent 无关;
* `wt-gatekeeper` 子代理 —— 读分支状态、重跑 gate、看 diff,agent 无关;
* opened-tabs 账本与 close 权限模型 —— 键是 surface UUID,与 agent 无关。

---

## 7. 兼容、回滚、测试

**兼容**:老行无 `agent=` → claude;`gwt-claude` 保留别名;未装 codex 的机器 `cca_available`
失败 → 明确报错,不静默。

**回滚**:删 `cc-agents/codex.sh` + `gwt-agent claude` + 重跑 `install.sh`。驱动表重构本身
(第 1 期)若要回滚则需 revert,故第 1 期必须以"claude 路径断言一条不改地全绿"为交付条件。

**测试**:
* `test.sh` 新增表驱动节:同一组断言对每个 agent 各跑一遍;
* **既有 claude 断言一条不许改** —— 这是驱动表重构无回归的唯一证明;
* 新增 fixture:假 codex 驱动(命令替身),使派发逻辑在没装 codex 的机器上也能测;
* 时间敏感与 TSV 读取的既有纪律(awk -F'\t'、age 桶中央)原样适用。

---

## 8. 探针清单(实施前必须先跑,各自独立、都很小)

| # | 问题 | 影响 |
|---|---|---|
| **P1** | codex 在 linked worktree 里 `workspace-write` 沙箱能否正常 `git add/commit`(`.git` 在沙箱外) | 决定是否要 `--add-dir <git-common-dir>`;可能改变默认档 |
| **P2** | 启动行 `-c projects."<dir>".trust_level="trusted"` 的引号能否成立 | 决定预授信走零文件写还是改 config.toml |
| **P3** | codex TUI 的 ready 标记与输入行形态 | `cca_tui_markers` / `cca_composer_patterns` 的模式表。**注意**:本机提示符是 `ﰲ` 不是 `❯`(见 memory) |
| **P4** | `cmux hooks codex install` 后 codex 会话是否进 `~/.cmuxterm/claude-hook-sessions.json` | resume 走 A 档(零代码)还是 B 档 |
| **P5** | codex `[hooks]` 的配置落点、负载形状、`trusted_hash` 能否自动化;负载里有没有 cwd | status 边车能否成立 |
| **P6** | codex `PostToolUse` 负载里 shell 命令的形态(字符串还是数组) | 入口 ② 适配器的写法 |
| **P7** | `cmux codex-teams` 有没有 `--teammate-mode` 类似开关 | 是否需要对等地强制 in-process(claude 侧因 split pane 竞态而强制) |

---

## 9. 分期

| 期 | 内容 | 完成后拿到什么 |
|---|---|---|
| **0** | P1-P7 探针 | 无产出代码,但可能改本设计 |
| **1** | 驱动表重构 + claude 驱动(**零行为变化**) | 风险最高、收益是"之后都便宜";交付条件=既有断言全绿 |
| **2** | codex 驱动公开面(启动/权限/prompt/pretrust)+ board AGENT 列 + `gwt-agent` / `--agent` | **需求 1(限流兜底)、2(特长分工)、4(横向对比)已满足** |
| **3** | status 边车 + resume(私有面,可降级) | board 对 codex 行可观测;断线可重建 |
| **4** | 入口 ② codex 当主控派发(hook 适配器)+ `agent-rules` 分发 | **需求 3(codex 当主控)满足** |

---

## 10. 明确不做(YAGNI)

* 不做第三个 agent 的驱动(gemini / opencode)—— 契约留口即可,不预先实现;
* 不做 codex 的 provider 维度(`--oss` / `--local-provider` / profile);
* 不做跨 agent 的会话迁移(claude 会话 resume 成 codex);
* 不做"按任务性质自动选 agent"(用户已否:判据表易漂);
* 不做 cmux Feed 与 board 的双向同步 —— Feed 是 cmux 的 UI,board 是我们的 TSV,各管各的。
