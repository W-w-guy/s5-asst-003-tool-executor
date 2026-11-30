# S5-ASST-003 助手工具调用执行器：权限与参数校验、写操作先确认

模型提出的工具调用统一经 `ToolExecutor.execute(tool_name, args, user, conversation)`
执行。本仓库覆盖工单【本单范围】的六步，两个示例工具（只读 1 个 + 内部写入 1 个），
订单点名的两个 HTTP 确认接口，`asst_tool_call` 落库与迁移，以及各条验收标准的测试。

## 技术栈（按【统一技术约定】）

Python 3.11+ · FastAPI · SQLAlchemy 2 · Alembic · PostgreSQL 16 · pytest。
连接串只从环境变量 `ASST_DATABASE_URL` 读取，代码里不留凭据。

## 运行与测试

```bash
pip install -r requirements.txt

# 0) 本机没有 PG 16 时，可选用内嵌实例（辅助脚本，不在依赖清单里）：
#    pip install pgserver && python tools/pg_local.py
#    它会把连接串写进 .pg_uri 并打印 export 命令

# 1) 指向一个 PostgreSQL 16 实例并建表
export ASST_DATABASE_URL='postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/asst1842'
python -m alembic upgrade head

# 2) 测试
python -m pytest -v            # 全部测试（71 条，含接口层与落库层）
python verify.py --strict      # 一键复跑（含变异、PII、打包闸门、幂等）
python tools/mutate.py         # 变异测试（每处改坏必须被抓到）
python tools/pii_scan.py       # 包内 PII 与客户名称扫描
python tools/selftest_gate.py  # 打包闸门 + 扫描器的自测
python tools/make_zip.py       # 打包（含变异残留闸门与幂等校验）
```

没有 PG 时测试会直接退出并打印提示（`returncode=3`），不会静默跳过——
「没跑」与「通过」在交付里必须是两件事。

## HTTP 接口（【本单范围】⑤）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/assistant/tool-calls/{id}/confirm` | 确认并执行；成功后推复核队列 |
| POST | `/api/assistant/tool-calls/{id}/reject` | 拒绝；不执行任何写入 |

身份取自 `Authorization: Bearer <token>`，由 S2-IAM 桩解析（`pkg/iam_stub.py::resolve_token`）。

| 情形 | HTTP | 错误码 |
|---|---|---|
| 确认成功 / 拒绝成功 | 200 | — |
| 非会话本人（含同一人换会话） | 403 | `CONFIRM_NOT_OWNER` |
| 超过 10 分钟未处理 | 410 | `CONFIRM_EXPIRED` |
| 已执行/已拒绝后再点一次 | 409 | `ALREADY_DECIDED` |
| 记录不存在或已软删除 | 404 | `TOOL_UNAVAILABLE` |
| 缺 token 或 token 无效 | 401 | `UNAUTHENTICATED` |

`{id}` 既接受业务号 `TC-xxxxxxxxxx`，也接受表主键 UUID（两种取法都测过）。

## asst_tool_call（【本单范围】⑥「所有调用写入 asst_tool_call」）

迁移：`migrations/versions/0001_create_asst_tool_call.py`（`alembic upgrade head` 建表）。

公共列按【统一技术约定】：`id`(UUID)、`org_id`、`site_id`、`created_at`、
`created_by`、`updated_at`、`deleted_at`（软删除）。业务列：`tool_call_id`、
`conversation_id`、`tool_name`、`kind`、`args`(JSONB)、`state`、`error_code`、
`actor_user_id`、`actor_session_id`、`identity`、`result`(JSONB)、`elapsed_ms`、
`decided_at`。

`state` 由数据库 CHECK 约束收口到六个值：`awaiting_confirmation` / `executed` /
`rejected` / `expired` / `timeout` / `denied`。合法流转只有一条主干：

```
awaiting_confirmation -> executed | rejected | expired | timeout
executed / timeout / denied    <- 入口即终态（只读成功 / 只读超时 / 被拒的调用）
```

终态不允许再流转——重复确认因此返回 409，而不是把 `executed` 再写一遍。
审计判据：**被拒的调用也留痕**（`state=denied` + `error_code`），否则「模型提过这个
工具但被拦住了」这件事在账本里消失。

## 执行顺序（不能重排）

`execute()` 里的顺序是刻意的：任一环提前或推后，AC1/AC2 的「调用次数为 0」就不成立。

| 步骤 | 规则 | 出处 |
|---|---|---|
| 0 | 每轮对话最多 5 次工具调用；第 6 次直接拒绝（被拒的尝试也占一次，见下） | 【本单范围】⑥ |
| 1 | 查注册表：不存在 / 未启用 / 被关停 / 角色不在可见角色里 → `TOOL_UNAVAILABLE`，不执行 | ① |
| 1b | 副作用声明一致性：`kind` 与 `writes_business_data` 冲突（如标成 `read_only` 却会写业务数据）→ `TOOL_KIND_CONFLICT`，不执行 | ① |
| 2 | IAM 校验 `required_permissions` + `data_scope`；失败 → `PERMISSION_DENIED`，**下游一次都不调用** | ② |
| 3 | `params_schema` 校验；失败 → `INVALID_ARGS` 并把错误清单回给模型，最多纠正 1 次 | ③ |
| 4 | `read_only`：带超时执行，超时即放弃等待并记 `timeout`（结果丢弃） | ④ |
| 5 | `internal_write`：不立即执行，生成 `awaiting_confirmation` 记录与确认卡片；确认后才执行并推复核队列 | ⑤ |
| 6 | 结果先脱敏（手机号/邮箱/身份证/`x-pii` 字段）再按 `max_result_chars` 截断，附 `truncated` | ⑥ |

## 判定口径（写死在这里，测试逐条锁住）

| 键 | 默认值 | 说明 |
|---|---|---|
| `MAX_TOOL_CALLS_PER_TURN` | 5 | 第 6 次拒绝；**被拒的尝试也计入**，否则预算会退化成「成功次数上限」，模型可无限试错 |
| `MAX_ARG_CORRECTIONS` | 1 | 参数错误回给模型纠正 1 次，第 2 次失败即放弃并标 `correction_exhausted` |
| `CONFIRM_TTL_SECONDS` | 600 | 599 秒可确认、601 秒判过期（两侧都测） |
| `CONFIRMABLE_STATES` | `awaiting_confirmation` | 已执行/已拒绝/已过期再点一次 → `ALREADY_DECIDED` |
| `MAX_RESULT_CHARS` | 2000 | 按「序列化后文本长度」截断，附 `truncated: true` 与 `…[truncated]` |
| `MASK_PII` | True | 手机号→`[PHONE]`（含 `138-0013-9000`／`138 0013 9000` 这类带分隔写法）、邮箱→`[EMAIL]`、身份证→`[IDCARD]`、`x-pii` 字段→`[REDACTED]` |
| `ALLOW_SERVICE_ACCOUNT_FALLBACK` | False | 身份不得回落到服务账号；`user_id` 为空也下传 `user:` |
| `writes_business_data` | 每工具显式声明 | 与 `kind` 互相校验：`read_only` 却声明会写 → 拒执行。只写 `kind` 是名义标注，误标就能绕开确认流程 |

## 目录

```
pkg/engine.py         口径与纯函数（截断/脱敏/量化/状态机）—— 变异锚点主要在这一层
pkg/executor.py       ToolExecutor 类 + 模块级转发；六步顺序与落库
pkg/store.py          asst_tool_call 的唯一写入口（insert / transition / soft_delete）
pkg/models.py         SQLAlchemy 2 模型
pkg/db.py             引擎与会话工厂（连接串只读环境变量）
pkg/api.py            FastAPI：两个确认接口与状态码映射
pkg/registry.py       工具注册表（只读 2 个、内部写入 1 个、关停与未启用各 1 个）
pkg/iam_stub.py       S2-IAM 接口桩（权限判定 + token 解析，记录调用次数与身份）
pkg/gateway_stub.py   S5-GW 接口桩（AI 复核队列，记录入队次数）
pkg/downstream_stub.py 工具内部要访问的业务接口桩（会员档案/知识库/线索库）
migrations/           Alembic 环境与 0001 迁移（asst_tool_call）
tests/                按 AC 分项的测试 + 三项返工补齐用例，共 71 条
tools/                变异、PII 扫描、打包闸门、闸门自测、打包、本地起库（pg_local.py）
```

## 对接点（本单【依赖】：S2-IAM、S5-GW，按约定用接口桩先行）

| 依赖 | 桩文件 | 真实对接点 |
|---|---|---|
| S2-IAM（身份、角色与数据范围） | `pkg/iam_stub.py::check()` | 换成 IAM 的 HTTP 调用，返回 `(ok, reason)` 不变。角色→(权限, 范围) 的映射由 IAM 侧提供 |
| S2-IAM 身份解析 | `pkg/iam_stub.py::resolve_token()` | 换成 IAM 的 `/introspect`；返回 `{user_id, session_id, role}` 结构不变 |
| S5-GW（模型网关与 AI 复核队列） | `pkg/gateway_stub.py::push_review()` | 换成复核队列写入接口，payload 字段不变 |
| 会员/知识库/线索业务接口 | `pkg/downstream_stub.py` | 换成真实服务调用；**每个方法都必须带 `identity` 参数**，这是「不得用服务账号越权读取」的落点 |

本单依赖的上游是 S2-IAM 与 S5-GW 两个工单，两个都以接口桩先行：
IAM 桩提供权限判定与 token 解析，GW 桩提供复核队列入队计数。集成时按上表替换。

## 数据说明

全部为虚构数据：会员档案、联系人、线索均为自造，号码与邮箱是合成串且用拼接写法构造
（这样交付件自身的 PII 扫描在字面上 0 命中，运行期又能真跑一遍脱敏）。详见 `DATA_PROVENANCE.md`。
交付物中不出现客户名称，正文以「会员空间平台」等通用描述指代。
