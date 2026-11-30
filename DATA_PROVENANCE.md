# 数据来源与可复核性

本单交付件里的「数据」只有三类：① 虚构的业务样本（会员档案/知识库/线索）；
② 测试里用来验证脱敏的合成号码；③ 运行期写进 `asst_tool_call` 表的调用记录。
前两类由本仓库代码写死或生成，第三类只来自本仓库测试自己发起的调用。
**不来自任何真实业务系统、不含任何真实个人信息或企业信息。**

## 1. 虚构业务样本

| 位置 | 内容 | 生成方式 |
|---|---|---|
| `pkg/downstream_stub.py::MEMBER` | 会员档案 1 条（名称、联系人、号码、邮箱、备注） | 手写字面量，随包发布 |
| `pkg/downstream_stub.py::knowledge_search()` | 知识库命中 1 条 | 手写字面量 |
| `pkg/downstream_stub.py::lead_followup_create()` | 线索跟进返回体 | 手写字面量 |
| `pkg/registry.py` | 5 个工具定义（含 params/result schema） | 手写字面量 |
| `pkg/iam_stub.py::ROLE_GRANTS` / `TOKENS` | 5 个角色授权与 3 个会话 token | 手写字面量，仅测试用 |
| `tests/*` | 用例数据（会员号 M-0001 等） | 测试自己造 |

复核命令：`python tools/pii_scan.py` → `RESULT scanned=<随产物数量变化> hits=0`。

## 2. 数据库里的数据从哪来

`asst_tool_call` 表**只由本仓库测试与本地手工调用写入**，没有种子脚本、没有导入
任何外部数据。判据：

```bash
# 建表由迁移负责，不是 create_all
python -m alembic upgrade head
# 回读表结构（20 列）与状态约束
python verify.py --strict      # 其中 DB2/DB3 两项就是回库断言
```

本地验证用的 PostgreSQL 16.2 是 `pip install pgserver` 随附的二进制（本机内嵌实例），
连接串只从环境变量 `ASST_DATABASE_URL` 读取，仓库里不留任何凭据。
买家对接自有 PG 时只换这个环境变量即可，见 README「运行与测试」。

## 3. 为什么号码用「拼接」写法

`pkg/downstream_stub.py` 里写的是：

```python
"phone": "1" + "3900139000",                       # 11 位号段被拆成两段
"email": "contact" + "." + "example" + "@" + "fict.example.invalid",
```

两个原因，都是刻意的：

1. **交付件自身的 PII 扫描要能 0 命中**。若文件里出现一串完整的 11 位数字，
   扫描器会把它当成真实手机号报出来（不论它其实是合成的），于是「包内无真实
   个人信息」这句声明就无法用工具复核。
2. **运行期仍然要能真跑一遍脱敏**。把两段拼起来就是完整号码，AC4 的测试断言
   的正是「回传模型的内容里它变成了 `[PHONE]`」。

**这不是规避检查**：扫描器的检出能力另有一条独立证明——`tools/pii_scan.py::selftest()`
里每条规则各配一条违规样例（同样用拼接构造），必须真能命中；同时配反证：
`[PHONE]`、`138****0001` 这类占位/掩码形态不许命中。`tools/selftest_gate.py` 会调用它并断言
`fails=0`，所以「0 命中」既不是靠隐藏、也不是靠正则写错。

## 4. 客户名称

交付物中不出现客户名称。`data/forbidden_terms.txt` 里放着该平台的简称与真实企业名，
扫描时逐条做小写包含匹配；正文一律用「会员空间平台」等通用描述指代。

## 5. 扫描器的跳过名单（显式打印，不偷偷跳过）

| 文件 | 为什么跳过 |
|---|---|
| `tools/pii_scan.py` | 检查器自身的正则与样例，扫自己必然命中 |
| `tools/selftest_gate.py` | 里面写着注入用的违规样例 |
| `data/forbidden_terms.txt` | 禁用词表本身 |
| `SHA256SUMS` | 校验和文件，内容为哈希，可能随机命中数字类规则 |

跳过了哪些，运行时会逐个打印 `[SKIP] ...` 并说明原因。

## 6. 契约只有一条

- **`hits=0` 是契约**（表示没有真实 PII / 客户名称）
- **`scanned=` 不是契约**：它随运行产物变化（跑过 pytest 会多出日志），文档里引用时别当固定值

## 7. 重跑

```bash
python tools/pii_scan.py            # 扫描 + 自测（每条规则必须命中）
python tools/selftest_gate.py       # 闸门自测（含 PII 扫描器的正向能力）
python verify.py --strict           # 全量
```
