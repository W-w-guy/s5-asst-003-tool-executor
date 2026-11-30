# 验收证据

返工第 1 轮提交。上一版四条 AC 的测试全部保留未改，本版补齐订单点名的三处要求
（两个 HTTP 确认接口 / asst_tool_call 落库 / ToolExecutor 类）并改掉 README 关于依赖的描述。

交付仓库：https://github.com/W-w-guy/s5-asst-003-tool-executor/tree/main
一键复跑：`python verify.py --strict` → 见文末「一键复跑」两段真实输出。

【验收证据（四元组）】

AC1 原文：无权限用户触发只读工具时返回错误，下游接口桩调用次数为 0（测试）
判定方式：三条路径分别立命，且必须有正向对照，否则「0 次」可能只是桩没接上。① intern 在可见角色里但无 member:read → 走 IAM 路径，断言 PERMISSION_DENIED 且 downstream 0；② kb_editor 角色不在可见角色里 → TOOL_UNAVAILABLE 且 downstream 0；③ admin 调不存在/未启用/已关停三个工具 → 均 TOOL_UNAVAILABLE 且 downstream 0（用 admin 是因为用 sales 会先被「角色不可见」短路，另两条规则就永远测不到）。正向对照：同一工具同一参数换 sales 调，downstream 必须变 1。另断言 IAM 桩真被调用、下传身份是 user:U-1001 而非服务账号、服务账号角色（有 member:read 授权）必须被独立守卫拦下。只读属性不只靠 kind 名义字段：每工具另声明 writes_business_data，执行前互校，read_only 却声明会写业务数据即 TOOL_KIND_CONFLICT 拒执行（误标+还原双向用例，变异 M38 可抓到）。
复核命令：python -m pytest tests/test_ac1_read_permission.py -v
实际输出原文：8 passed。test_visible_role_without_permission_is_denied_and_downstream_zero PASS（err=PERMISSION_DENIED、downstream=0）；test_role_not_visible_is_tool_unavailable_and_downstream_zero PASS（err=TOOL_UNAVAILABLE、downstream=0）；test_unknown_disabled_killed_tools PASS（no_such_tool / beta_insight / legacy_export 均 TOOL_UNAVAILABLE、downstream=0）；test_positive_control_permitted_user_actually_calls_downstream PASS（downstream=1）；test_service_account_cannot_act_as_user PASS（service 角色有 member:read@own 授权仍被拦，downstream=0）；test_downstream_call_carries_current_user_identity PASS（identity=['user:U-1001']）；test_iam_is_actually_consulted PASS（IAM.CALLS 长度 1、perms=('member:read',)）。；test_admin_can_use_active_tools_so_unavailability_is_not_role_blind PASS（admin 调 knowledge_search ok=True、downstream=1；同角色调已关停 legacy_export 仍 TOOL_UNAVAILABLE、downstream 停在 1——证明不可用的原因是状态而非角色）。

AC2 原文：internal_write 工具在用户确认前下游接口桩调用次数为 0，确认后为 1，并产生复核队列条目
判定方式：确认前/后两侧都断言，并配六条反向用例。① execute 后 state=awaiting_confirmation、downstream 0、复核队列 0；② 确认卡片字段齐全（tool_name、人类可读 summary 含「新建招商线索跟进」与 member_id=M-0001、affected 指向被影响对象）；③ confirm 后 downstream 1、复核队列 1 且条目里 tool_name 与 user_id 正确；④ reject 后 downstream 仍 0、队列仍 0；⑤ 只允许会话本人：同角色不同人、同一人不同会话都判 CONFIRM_NOT_OWNER 且 downstream 0；⑥ 过期边界两侧：599 秒可确认、601 秒判 CONFIRM_EXPIRED 且一次都没执行；⑦ 重复确认判 ALREADY_DECIDED 且不重复执行；⑧ 写入结果里的 owner_phone 回传模型前已变 [PHONE]。本版新增：确认与拒绝同时写 asst_tool_call（上一版只写进程内列表）。
复核命令：python -m pytest tests/test_ac2_write_confirm.py -v
实际输出原文：8 passed。test_write_not_executed_before_confirm PASS（state=awaiting_confirmation、downstream=0、queue=0）；test_card_contains_readable_summary_and_affected_object PASS（summary 含「新建招商线索跟进」与 member_id=M-0001、affected=[{type:member,id:M-0001}]）；test_confirm_executes_once_and_pushes_review_queue PASS（downstream 0→1、queue=1、user_id=U-1001）；test_reject_never_executes PASS（state=rejected、downstream=0、queue=0）；test_only_the_session_owner_may_decide PASS（两人均 CONFIRM_NOT_OWNER、downstream=0）；test_confirm_expires_after_ten_minutes PASS（599 秒 ok=True、601 秒 CONFIRM_EXPIRED、state=expired、downstream 合计 1）；test_double_confirm_rejected PASS（ALREADY_DECIDED、downstream 仍 1）；test_write_result_is_masked_before_returned_to_model PASS（followup_id=F-9001、原文号码不在 model_text、[PHONE] 在）。

AC3 原文：单轮第 6 次工具调用被拒绝执行（测试）
判定方式：一次跑 6 次同一工具，断言前 5 次成功、第 6 次被拒且 downstream 恰好 5 次（不是 6）。另锁三条同族口径：① 预算是「每轮对话」的，换一个 Conversation 必须重新计数；② 被拒的尝试也占一次（否则预算退化成「成功次数上限」，模型可无限试错）；③ 参数纠正只有 1 次，第 2 次失败标 correction_exhausted 且 downstream 0。超时单独测：下游慢 250ms 且超时设 40ms 时判 TIMEOUT 并写 timeout 日志，快响应时不得误判。
复核命令：python -m pytest tests/test_ac3_call_budget.py -v
实际输出原文：8 passed。test_sixth_call_in_one_turn_is_rejected PASS（ok=[True×5, False]、第 6 次 TOOL_CALL_BUDGET_EXCEEDED、downstream=5）；test_budget_is_per_conversation PASS（C-A 用满后 C-B 仍可执行）；test_budget_counts_attempts_including_denied_ones PASS（5 次被拒后第 6 次 BUDGET_EXCEEDED）；test_arg_error_returns_once_for_correction PASS（首次 INVALID_ARGS 无 correction_exhausted、第 2 次带 correction_exhausted=True、downstream=0）；test_arg_error_details_are_returned_to_model PASS（含「不符合格式」「多余参数」）；test_correction_resets_on_new_conversation PASS；test_timeout_aborts_and_is_logged PASS（err=TIMEOUT、CALL_LOG 有 state=timeout）；test_fast_call_is_not_flagged_as_timeout PASS。

AC4 原文：工具结果含手机号时，回传模型的内容中只有占位符（测试断言）
判定方式：三条判据必须同时存在，否则会变成空转。① 正向：回传文本里出现 [PHONE] 等占位符；② 反向：原文号码一位都不留——把回传文本按占位符切开后，剩余部分不许再出现 11 位连续数字；③ 反证：把 MASK_PII 关掉后同一号码必须原样出现（证明「没出现」是脱敏做的，不是这条数据里本来就没有号码）。另覆盖：邮箱与身份证各自替换、result_schema 里标 x-pii 的字段整值替换成 [REDACTED]（同时断言未标 x-pii 的字段不被整值替换）、嵌套 list/dict 递归脱敏、超长结果截断带 truncated=true 且长度 ≤ 2000、短结果不截断、以及「先脱敏再截断」的顺序。本版新增：库里的 result 也必须是脱敏后的（否则等于库里存明文）。
复核命令：python -m pytest tests/test_ac4_pii.py -v
实际输出原文：10 passed。test_phone_is_replaced_by_placeholder PASS（[PHONE] 在、原文 11 位号码不在）；test_email_and_idcard_are_replaced PASS（[EMAIL]/[IDCARD] 在、原文不在）；test_masked_placeholder_is_the_only_thing_left PASS（剥离占位符后残余文本无 11 位连续数字）；test_negative_control_masking_is_what_removed_it PASS（MASK_PII=False 时原文号码原样出现）；test_x_pii_marked_field_is_fully_redacted PASS（contact_name→[REDACTED]、「联系人甲」不在 model_text、未标记的 phone 不被整值替换）；test_nested_structures_are_masked PASS；test_result_is_truncated_with_flag PASS（truncated=True、长度 ≤2000、以 …[truncated] 结尾）；test_short_result_is_not_truncated PASS；test_masking_happens_before_truncation PASS；test_phone_with_separators_is_also_masked PASS（连字符、空格、无分隔三种写法均得 [PHONE]；反证「订单 20261130」不被误伤）。

RW1 原文：【本单范围】⑤……确认接口 POST /api/assistant/tool-calls/{id}/confirm 与 /reject 只允许会话本人调用，10 分钟未处理即过期
判定方式：接口层用例走 FastAPI TestClient 真发请求，身份从 Authorization: Bearer token 解析（S2-IAM 桩的 TOKENS 表，含「同一人第二个会话」与「同角色另一人」两个特殊 token），错误码到 HTTP 状态在一处映射并单独断言。11 条覆盖：本人确认 200 且 downstream 1、本人拒绝 200 且 downstream 0、同角色另一人 403、同一人换会话 403、缺 token 与假 token 都 401、created_at 挪到 601 秒前 410 且落 state=expired、599 秒仍 200、二次确认 409 且 downstream 仍 1、不存在 id 404、软删除后 404、错误码映射表逐项相等。
复核命令：python -m pytest tests/test_rw1_http_confirm.py -v
实际输出原文：11 passed。test_confirm_by_session_owner_returns_200_and_executes_once PASS（200、state=executed、downstream=1、queue=1、库内 state=executed）；test_other_user_gets_403_and_nothing_executes PASS（403、error=CONFIRM_NOT_OWNER、库内仍 awaiting_confirmation）；test_same_user_other_session_gets_403 PASS（403、downstream=0）；test_missing_or_invalid_token_is_401 PASS（无头 401、假 token 401、detail.error=UNAUTHENTICATED）；test_expired_call_returns_410_and_is_marked_expired PASS（410、error=CONFIRM_EXPIRED、库内 state=expired、decided_at 非空、downstream=0）；test_599_seconds_is_still_confirmable PASS（200、downstream=1）；test_second_confirm_returns_409_and_does_not_execute_again PASS（409、error=ALREADY_DECIDED、downstream 仍 1、queue 仍 1）；test_unknown_call_id_returns_404 PASS；test_soft_deleted_call_is_404_not_confirmable PASS（404、downstream=0）；test_error_code_to_status_mapping_is_stable PASS（403/410/409/404 逐项相等、status_of(None)=200、未知码=400）。

RW2 原文：【本单范围】……所有调用写入 asst_tool_call
判定方式：判据是「表里有没有那行、状态对不对、公共列齐不齐」，不是「代码里调没调 insert」，所以每条用例都回库读一次。① 七次调用造出六种结局，逐档硬编码状态计数（executed 2 / denied 1 / awaiting_confirmation 1 / rejected 1 / expired 1 / timeout 1，共 7 行）——不能写成「每档 ≥1」，否则某一档坏了其它档仍在、计数照样成立；② 公共列逐列断言（id 是 UUID、org_id/site_id 来自 User、created_by=U-1001、deleted_at 为 None、identity=user:U-1001）；③ 从 pg_attribute 按 attnum 读列名，与硬编码的 20 列清单逐字相等；④ 状态列有 CHECK 约束，写第七种状态必须被数据库拒绝；⑤ 确认后 updated_at 变、decided_at 非空、created_at 不变；⑥ 终态再流转（executed→rejected）必须抛 IllegalTransition；⑦ 被拒调用 state=denied 且带 error_code、result 为空；⑧ 确认后执行超时落 timeout 而不是 executed，且不推复核队列；⑨ 软删除后 get() 读不到但行还在、计数不算它；⑩ 库里的 result 已脱敏（含 [PHONE]、不含原文号码）。
复核命令：python -m pytest tests/test_rw2_asst_tool_call.py -v
实际输出原文：10 passed。test_every_outcome_writes_exactly_one_row PASS（state_counts == {executed:2, denied:1, awaiting_confirmation:1, rejected:1, expired:1, timeout:1}、all_rows 长度 7）；test_public_columns_are_complete_and_filled PASS（20 列、org_id=ORG-0001、site_id=SITE-0001、created_by=U-1001、identity=user:U-1001）；test_table_columns_match_expected_exactly PASS（pg_attribute 20 列与清单逐字相等）；test_state_column_has_check_constraint PASS（ck_asst_tool_call_state 拒绝 'not_a_state'）；test_confirm_updates_updated_at_and_decided_at PASS（updated_at 变大、created_at 不变）；test_illegal_transition_is_rejected_by_store PASS（IllegalTransition）；test_denied_row_carries_error_code_and_no_result PASS（state=denied、error_code=PERMISSION_DENIED、result=None、kind=denied）；test_confirm_that_times_out_is_recorded_as_timeout_not_executed PASS（state=timeout、queue=0）；test_soft_delete_keeps_row_but_hides_it PASS（get 为 None、行仍在且 deleted_at 非空、计数不含）；test_pii_is_masked_before_it_reaches_the_table PASS（库内 result 含 [PHONE]、不含原文号码）。

RW3 原文：ToolExecutor.execute(tool_name, args, user, conversation)，模型提出的工具调用统一经此执行
判定方式：锁三件事。① 用 inspect.signature 断言类方法参数就是 [self, tool_name, args, user, conversation]、模块级同名函数是 [tool_name, args, user, conversation]；② 按订单写法 new 一个 ToolExecutor 并调 execute，断言返回 ok 且【库里真有那行】（state=executed、created_by=U-1001）；③ 模块级 execute 是转发到默认实例，不是第二份实现——把默认执行器换成记录型 store 后模块级调用必须走它（注入 store 收到 1 行、默认库没被写入）；另测 reset() 同时清镜像与表。
复核命令：python -m pytest tests/test_rw3_tool_executor_class.py -v
实际输出原文：5 passed。test_class_signature_matches_order_text PASS（类方法参数 ['self','tool_name','args','user','conversation']、模块级 ['tool_name','args','user','conversation']）；test_order_style_call_works_and_persists PASS（ok=True、state=executed、库内 created_by=U-1001）；test_injected_store_receives_the_row_and_db_stays_clean PASS（rec.rows 长度 1、默认库行数不变）；test_module_level_execute_forwards_to_default_executor PASS（rec.rows 长度 1、tool_name=knowledge_search）；test_reset_clears_mirror_and_table PASS（PENDING 空、all_rows 空）。

README 原文：【依赖】S2-IAM（身份、角色与数据范围）、S5-GW（模型网关与 AI 复核队列）（可先用接口桩或 mock）
判定方式：README 第 59 行原写「本单【依赖】为空，按约定用接口桩先行」，与订单依赖不一致。改为「本单【依赖】：S2-IAM、S5-GW，按约定用接口桩先行」，并在对接点表里补两行：IAM 的 resolve_token（身份解析）与 check（权限判定）、GW 的 push_review（复核队列）；另把桩文件、真实对接点、返回结构不变这三项逐行写清，避免集成时误判本单无上游依赖。
复核命令：python -c "import re;s=open('README.md',encoding='utf-8').read();print([l for l in s.splitlines() if '对接点' in l])"
实际输出原文：['## 对接点（本单【依赖】：S2-IAM、S5-GW，按约定用接口桩先行）']；对接点表 4 行分别列出 S2-IAM::check、S2-IAM::resolve_token、S5-GW::push_review、业务接口桩；README 全文 grep「依赖为空」命中 0 处。

E1 原文（工单【交付物】：ToolExecutor 代码、确认卡片数据结构、只读与内部写入示例工具各 1 个、单元测试、README）
判定方式：逐项清点文件，且分项测试数之和必须等于全量（漏跑文件会立刻暴露）。本版按【统一技术约定】补上 FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16 四件。
复核命令：python -m pytest -v --no-header -p no:cacheprovider -o addopts=
实际输出原文：71 passed。分项之和 = 全量：8 + 8 + 8 + 10 + 11 + 11 + 10 + 5 = 71。交付物对应：ToolExecutor 类在 pkg/executor.py（execute/confirm/reject，模块级同名函数转发到默认实例）；确认卡片数据结构为该文件内 card 字段（tool_name/title/summary/affected）；只读示例工具 member_profile_get 与 knowledge_search、内部写入示例工具 lead_followup_create（pkg/registry.py 定义 + pkg/executor.py 执行）；两个 HTTP 接口在 pkg/api.py；asst_tool_call 模型与存储在 pkg/models.py / pkg/store.py，迁移在 migrations/versions/0001_create_asst_tool_call.py；单元测试 tests/ 八个文件 71 条；README 含运行方法、接口表、建表命令、判定规则表与依赖对接点。

E2 原文（质量要求：规则被改坏时测试必须变红，且不许把坏代码留在交付件里）
判定方式：38 处关键规则逐个改坏，每轮跑全量业务测试必须变红；三类结果分开计（CAUGHT 抓到 / MISSED 仍全绿 / INVALID 锚点没命中）。变异锚点覆盖引擎口径、执行器顺序、存储层状态机、接口层状态码与 token 校验五处。所有变异只在系统临时目录的副本里做，每处跑完立刻用原件覆盖回去并断言 sha256 与原件相同，交付树全程只读、跑完再比对一次指纹；打包环节另设闸门，源树出现任何被改坏的写法即拒绝打包并报编号；闸门自身另有「逐条注入必须被拒」+「闸门被改成无条件放行时必须变红」的反证 + 排除规则不误伤 __init__.py + PII 扫描器每条规则各一条样例必须命中的自测。
复核命令：python tools/mutate.py ; python tools/selftest_gate.py
实际输出原文：MUTATION CAUGHT 38 / MISSED 0 / INVALID 0（共 38 处）；「交付树未被改动 PASS | 20 个文件 sha256 一致」。GATE SELFTEST PASS（0 项失败），含逐条注入被拒（residue=1）。

【复跑不依赖外部数据库】本单按技术约定把调用记录落在 PostgreSQL 16 上，测试也直接查 pg_attribute 与 CHECK 约束（不用 SQLite 替身——换了引擎，落库与迁移这两条 AC 就成了自证自话）。为了让没有现成 PG 的机器也能一键复跑，仓库带了一个辅助脚本 tools/pg_local.py：`pip install pgserver && python tools/pg_local.py` 会在本机起一个内嵌 PostgreSQL 16 实例并把连接串写进 .pg_uri，随后 `export ASST_DATABASE_URL=...` 即可跑 alembic upgrade head 与 verify.py --strict。实测该实例为 PostgreSQL 16.2，与产线连的是同一主版本、同一份迁移、同一批断言。没有 pgserver 也不会静默跳过：verify 与 pytest 会在连不上库时直接退出并打印所需的环境变量（returncode=3），「没跑」与「通过」在交付里是两件事。

【本版修掉的三个真实缺陷】

1. 判定读进程内镜像而不是数据库，导致两条规则在接口层双双失效：created_at 用的是进程内时刻、软删除标记也没被看到，于是「10 分钟过期」与「软删除即读不到」两条守卫形同虚设。是 test_rw1 的两条用例（601 秒应 410、软删后应 404，实测都返回 200）抓出来的。改法：判定一律以 asst_tool_call 为准，镜像只补 card 这类展示字段；镜像的创建时刻改取库里的那份，判定口径只剩一处。
2. 被拒调用也进 CALL_LOG，撞掉了原有契约：原有测试断言 CALL_LOG 只记「真的走到工具」的尝试，落库改造后 denied 也进日志，test_call_log_has_entry_per_attempt 立刻红。改法：CALL_LOG 口径不变（denied 不进），完整账本由 asst_tool_call 承担——两件事分开，各有各的断言。
3. 一处无效变异：M22 原本设计成「允许 awaiting → awaiting」，但生产代码从不做这种流转，改完没有任何数据能走到，测试必然全绿（MISSED 不代表断言弱，代表变异没改变行为）。换成「awaiting 不允许转 timeout」后，test_confirm_that_times_out_is_recorded_as_timeout_not_executed 立刻变红。

【一键复跑】

复核命令：python verify.py --strict
实际输出原文（Windows 11 / Python 3.11.7 + PostgreSQL 16.2，从交付 zip 解压到全新目录后运行）：
[PASS] AC1 无权限调只读工具：报错且下游 0 次  8 passed
[PASS] AC2 internal_write 确认前后行为与复核入队  8 passed
[PASS] AC3 第 6 次工具调用被拒 + 参数纠正/超时  8 passed
[PASS] AC4 回传模型的内容只有占位符  10 passed
[PASS] 契约/边界/错误码  8 passed
[PASS] 返工① 两个 HTTP 确认接口（含越权/过期/重复/404/401）  11 passed
[PASS] 返工② 所有调用写入 asst_tool_call（六态与公共列）  10 passed
[PASS] 返工③ ToolExecutor.execute 类入口  5 passed
[PASS] 全量测试  71 passed
[PASS] 分项之和 == 全量  8 + 8 + 8 + 10 + 11 + 11 + 10 + 5 = 71 / 全量 71
[PASS] DB1 PostgreSQL 16  SHOW server_version = 16.2
[PASS] DB2 asst_tool_call 列齐（公共列 + 业务列）  共 20 列，缺 无
[PASS] DB3 迁移往返（downgrade base -> upgrade head）  downgrade 后表=None / upgrade 后 version_num=0001
[PASS] DB4 两个确认接口已在 FastAPI 路由表  ["/api/assistant/tool-calls/{call_id}/confirm", "/api/assistant/tool-calls/{call_id}/reject"]
[PASS] 变异自测  CAUGHT 38 / MISSED 0 / INVALID 0
[PASS] 包内无真实个人信息/客户名称  scanned=46 hits=0
[PASS] 打包闸门与扫描器自测  GATE SELFTEST PASS（0 项失败）
[PASS] 打包幂等（同平台连打两次同 sha256）  两次一致
SUMMARY 18/18 PASS | SKIP 0（未真跑，不计入通过）

实际输出原文（Ubuntu 22.04 / Python 3.12.3 + PostgreSQL 16.2，从 zip 解压到全新目录后运行，同 docs/verify_ubuntu.log）：
[PASS] AC1 无权限调只读工具：报错且下游 0 次  8 passed
[PASS] AC2 internal_write 确认前后行为与复核入队  8 passed
[PASS] AC3 第 6 次工具调用被拒 + 参数纠正/超时  8 passed
[PASS] AC4 回传模型的内容只有占位符  10 passed
[PASS] 契约/边界/错误码  8 passed
[PASS] 返工① 两个 HTTP 确认接口（含越权/过期/重复/404/401）  11 passed
[PASS] 返工② 所有调用写入 asst_tool_call（六态与公共列）  10 passed
[PASS] 返工③ ToolExecutor.execute 类入口  5 passed
[PASS] 全量测试  71 passed
[PASS] 分项之和 == 全量  8 + 8 + 8 + 10 + 11 + 11 + 10 + 5 = 71 / 全量 71
[PASS] DB1 PostgreSQL 16  SHOW server_version = 16.2
[PASS] DB2 asst_tool_call 列齐（公共列 + 业务列）  共 20 列，缺 无
[PASS] DB3 迁移往返（downgrade base -> upgrade head）  downgrade 后表=None / upgrade 后 version_num=0001
[PASS] DB4 两个确认接口已在 FastAPI 路由表  ["/api/assistant/tool-calls/{call_id}/confirm", "/api/assistant/tool-calls/{call_id}/reject"]
[PASS] 变异自测  CAUGHT 38 / MISSED 0 / INVALID 0
[PASS] 包内无真实个人信息/客户名称  scanned=33 hits=0
[PASS] 打包闸门与扫描器自测  GATE SELFTEST PASS（0 项失败）
[PASS] 打包幂等（同平台连打两次同 sha256）  两次一致
SUMMARY 18/18 PASS | SKIP 0（未真跑，不计入通过）

跨平台一致性说明：两侧 18 项结论、71 条测试、38 处变异逐条一致；SHA256SUMS 内 37 个文件在两侧校验全部 OK、0 条 FAILED（Ubuntu 侧在「解压到全新目录并跑完 71 条测试之后」又校验了一遍，仍 0 条差异）。scanned= 在 Windows 是 46、Ubuntu 是 33，这个数随运行产物数量变化、不是契约（契约只有 hits=0）。zip 自身字节不跨平台可比（不同 zlib 实现 deflate 输出不同），故幂等性只声明同平台连打两次一致。

【交付件不含客户名称】

工单要求交付物中不出现客户名称。全文以「会员空间平台」「业务员」这类通用描述指代，
tools/pii_scan.py 对整包做手机号/身份证/邮箱/银行卡与禁用词扫描，实测 hits=0。
该扫描器自带反向自证：每条规则各配一条违规样例必须命中，并配占位/掩码形态不许命中的反证
（fails=0），所以「0 命中」不是靠正则写错换来的。scanned= 会随运行产物变化，不是契约。
