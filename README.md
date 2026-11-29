# S5-ASST-003 助手工具调用执行器：权限与参数校验、写操作先确认

模型提出的工具调用统一经 `ToolExecutor.execute(tool_name, args, user, conversation)`
执行。本仓库覆盖工单【本单范围】的六步，两个示例工具（只读 1 个 + 内部写入 1 个），
以及四条验收标准各自的测试。

零第三方依赖：`pytest` 之外不需要任何库，买家 clone 下来即可复跑。

## 运行与测试

```bash
python -m pytest -v            # 全部测试（39 条）
python verify.py --strict      # 一键复跑（含变异、PII、打包闸门、幂等）
python tools/mutate.py         # 变异测试（20 处改坏必须全被抓到）
python tools/pii_scan.py       # 包内 PII 与客户名称扫描
python tools/selftest_gate.py  # 打包闸门 + 扫描器的自测
python tools/make_zip.py       # 打包（含变异残留闸门与幂等校验）
```

## 执行顺序（不能重排）

`execute()` 里的顺序是刻意的：任一环提前或推后，AC1/AC2 的「调用次数为 0」就不成立。

| 步骤 | 规则 | 出处 |
|---|---|---|
| 0 | 每轮对话最多 5 次工具调用；第 6 次直接拒绝（被拒的尝试也占一次，见下） | 【本单范围】⑥ |
| 1 | 查注册表：不存在 / 未启用 / 被关停 / 角色不在可见角色里 → `TOOL_UNAVAILABLE`，不执行 | ① |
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
| `MASK_PII` | True | 手机号→`[PHONE]`、邮箱→`[EMAIL]`、身份证→`[IDCARD]`、`x-pii` 字段→`[REDACTED]` |
| `ALLOW_SERVICE_ACCOUNT_FALLBACK` | False | 身份不得回落到服务账号；`user_id` 为空也下传 `user:` |

## 目录

```
pkg/engine.py         口径与纯函数（截断/脱敏/量化）—— 变异测试的锚点主要在这一层
pkg/executor.py       execute / confirm / reject，六步顺序
pkg/registry.py       工具注册表（只读 2 个、内部写入 1 个、关停与未启用各 1 个）
pkg/iam_stub.py       S2-IAM 接口桩（记录调用次数与身份）
pkg/gateway_stub.py   S5-GW 接口桩（AI 复核队列，记录入队次数）
pkg/downstream_stub.py 工具内部要访问的业务接口桩（会员档案/知识库/线索库）
tests/                按 AC 分项的测试，39 条
tools/                变异、PII 扫描、打包闸门、闸门自测、打包
```

## 对接点（本单【依赖】为空，按约定用接口桩先行）

| 依赖 | 桩文件 | 真实对接点 |
|---|---|---|
| S2-IAM（身份、角色与数据范围） | `pkg/iam_stub.py::check()` | 换成 IAM 的 HTTP 调用，返回 `(ok, reason)` 不变。角色→(权限, 范围) 的映射由 IAM 侧提供 |
| S5-GW（模型网关与 AI 复核队列） | `pkg/gateway_stub.py::push_review()` | 换成复核队列写入接口，payload 字段不变 |
| 会员/知识库/线索业务接口 | `pkg/downstream_stub.py` | 换成真实服务调用；**每个方法都必须带 `identity` 参数**，这是「不得用服务账号越权读取」的落点 |

## 数据说明

全部为虚构数据：会员档案、联系人、线索均为自造，号码与邮箱是合成串且用拼接写法构造
（这样交付件自身的 PII 扫描在字面上 0 命中，运行期又能真跑一遍脱敏）。详见 `DATA_PROVENANCE.md`。
交付物中不出现客户名称，正文以「会员空间平台」等通用描述指代。
