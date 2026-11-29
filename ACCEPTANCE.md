# 验收证据

逐条对应工单四条验收标准，给出可复核命令与真实输出原文。所有输出均为实际运行结果
（Windows 11 / Python 3.11.7 与 Ubuntu 22.04 / Python 3.12.3 各跑一遍，见 docs/）。

交付仓库：https://github.com/W-w-guy/s5-asst-003-tool-executor/tree/main
一键复跑：`python verify.py --strict` → 11/11 PASS。

【验收证据（四元组）】

AC1 原文：无权限用户触发只读工具时返回错误，下游接口桩调用次数为 0（测试）
判定方式：三条路径分别立命，且必须有正向对照，否则「0 次」可能只是桩没接上。① intern 在可见角色里但无 member:read → 走 IAM 路径，断言 PERMISSION_DENIED 且 downstream 0；② kb_editor 角色不在可见角色里 → TOOL_UNAVAILABLE 且 downstream 0；③ admin 调不存在/未启用/已关停三个工具 → 均 TOOL_UNAVAILABLE 且 downstream 0（用 admin 是因为用 sales 会先被「角色不可见」短路，另两条规则就永远测不到）。正向对照：同一工具同一参数换 sales 调，downstream 必须变 1。另断言 IAM 桩真被调用（证明判断不在 executor 里写死）、下传身份是 user:U-1001 而非服务账号、服务账号角色（有 member:read 授权）必须被独立守卫拦下。
复核命令：python -m pytest tests/test_ac1_read_permission.py -v
实际输出原文：7 passed。test_visible_role_without_permission_is_denied_and_downstream_zero PASS（err=PERMISSION_DENIED、downstream=0）；test_role_not_visible_is_tool_unavailable_and_downstream_zero PASS（err=TOOL_UNAVAILABLE、downstream=0）；test_unknown_disabled_killed_tools PASS（no_such_tool / beta_insight / legacy_export 均 TOOL_UNAVAILABLE、downstream=0）；test_positive_control_permitted_user_actually_calls_downstream PASS（downstream=1）；test_service_account_cannot_act_as_user PASS（service 角色有 member:read@own 授权仍被拦，downstream=0）；test_downstream_call_carries_current_user_identity PASS（identity=['user:U-1001']）；test_iam_is_actually_consulted PASS（IAM.CALLS 长度 1、perms=('member:read',)）。

AC2 原文：internal_write 工具在用户确认前下游接口桩调用次数为 0，确认后为 1，并产生复核队列条目
判定方式：确认前/后两侧都断言，并配四条反向用例。① execute 后 state=awaiting_confirmation、downstream 0、复核队列 0；② 确认卡片字段齐全（tool_name、人类可读 summary 含「新建招商线索跟进」与 member_id=M-0001、affected 指向被影响对象）；③ confirm 后 downstream 1、复核队列 1 且条目里 tool_name 与 user_id 正确；④ reject 后 downstream 仍 0、队列仍 0；⑤ 只允许会话本人：同角色不同人、同一人不同会话都判 CONFIRM_NOT_OWNER 且 downstream 0；⑥ 过期边界两侧：599 秒可确认、601 秒判 CONFIRM_EXPIRED 且一次都没执行；⑦ 重复确认判 ALREADY_DECIDED 且不重复执行；⑧ 写入结果里的 owner_phone 回传模型前已变 [PHONE]。
复核命令：python -m pytest tests/test_ac2_write_confirm.py -v
实际输出原文：8 passed。test_write_not_executed_before_confirm PASS（state=awaiting_confirmation、downstream=0、queue=0）；test_card_contains_readable_summary_and_affected_object PASS（summary 含「新建招商线索跟进」与 member_id=M-0001、affected=[{type:member,id:M-0001}]）；test_confirm_executes_once_and_pushes_review_queue PASS（downstream 0→1、queue=1、user_id=U-1001）；test_reject_never_executes PASS（state=rejected、downstream=0、queue=0）；test_only_the_session_owner_may_decide PASS（两人均 CONFIRM_NOT_OWNER、downstream=0）；test_confirm_expires_after_ten_minutes PASS（599 秒 ok=True、601 秒 CONFIRM_EXPIRED、state=expired、downstream 合计 1）；test_double_confirm_rejected PASS（ALREADY_DECIDED、downstream 仍 1）；test_write_result_is_masked_before_returned_to_model PASS（followup_id=F-9001、原文号码不在 model_text、[PHONE] 在）。

AC3 原文：单轮第 6 次工具调用被拒绝执行（测试）
判定方式：一次跑 6 次同一工具，断言前 5 次成功、第 6 次被拒且 downstream 恰好 5 次（不是 6）。另锁三条同族口径：① 预算是「每轮对话」的，换一个 Conversation 必须重新计数；② 被拒的尝试也占一次（否则预算退化成「成功次数上限」，模型可无限试错）；③ 参数纠正只有 1 次，第 2 次失败标 correction_exhausted 且 downstream 0。超时单独测：下游慢 4000ms 时判 TIMEOUT 并写 timeout 日志，快响应时不得误判。
复核命令：python -m pytest tests/test_ac3_call_budget.py -v
实际输出原文：8 passed。test_sixth_call_in_one_turn_is_rejected PASS（ok=[True×5, False]、第 6 次 TOOL_CALL_BUDGET_EXCEEDED、downstream=5）；test_budget_is_per_conversation PASS（C-A 用满后 C-B 仍可执行）；test_budget_counts_attempts_including_denied_ones PASS（5 次被拒后第 6 次 BUDGET_EXCEEDED）；test_arg_error_returns_once_for_correction PASS（首次 INVALID_ARGS 无 correction_exhausted、第 2 次带 correction_exhausted=True、downstream=0）；test_arg_error_details_are_returned_to_model PASS（含「不符合格式」「多余参数」）；test_correction_resets_on_new_conversation PASS；test_timeout_aborts_and_is_logged PASS（err=TIMEOUT、CALL_LOG 有 state=timeout）；test_fast_call_is_not_flagged_as_timeout PASS。

AC4 原文：工具结果含手机号时，回传模型的内容中只有占位符（测试断言）
判定方式：三条判据必须同时存在，否则会变成空转。① 正向：回传文本里出现 [PHONE] 等占位符；② 反向：原文号码一位都不留——把回传文本按占位符切开后，剩余部分不许再出现 11 位连续数字；③ 反证：把 MASK_PII 关掉后同一号码必须原样出现（证明「没出现」是脱敏做的，不是这条数据里本来就没有号码）。另覆盖：邮箱与身份证各自替换、result_schema 里标 x-pii 的字段整值替换成 [REDACTED]（同时断言未标 x-pii 的字段不被整值替换）、嵌套 list/dict 递归脱敏、超长结果截断带 truncated=true 且长度 ≤ 2000、短结果不截断、以及「先脱敏再截断」的顺序（否则截断点会把号码劈成两半漏出前半段）。
复核命令：python -m pytest tests/test_ac4_pii.py -v
实际输出原文：9 passed。test_phone_is_replaced_by_placeholder PASS（[PHONE] 在、原文 11 位号码不在）；test_email_and_idcard_are_replaced PASS（[EMAIL]/[IDCARD] 在、原文不在）；test_masked_placeholder_is_the_only_thing_left PASS（剥离占位符后残余文本无 11 位连续数字）；test_negative_control_masking_is_what_removed_it PASS（MASK_PII=False 时原文号码原样出现）；test_x_pii_marked_field_is_fully_redacted PASS（contact_name→[REDACTED]、「联系人甲」不在 model_text、未标记的 phone 不被整值替换）；test_nested_structures_are_masked PASS；test_result_is_truncated_with_flag PASS（truncated=True、len=2000 附近 ≤2000、以 …[truncated] 结尾）；test_short_result_is_not_truncated PASS；test_masking_happens_before_truncation PASS。

E1 原文（工单【交付物】清单：ToolExecutor 代码、确认卡片数据结构、只读与内部写入示例工具各 1 个、单元测试、README）
判定方式：逐项清点文件，且分项测试数之和必须等于全量（漏跑文件会立刻暴露）。
复核命令：python -m pytest -v --no-header -p no:cacheprovider -o addopts=
实际输出原文：40 passed。分项之和 = 全量：AC1 7 + AC2 8 + AC3 8 + AC4 9 + 契约 8 = 40。交付物对应：ToolExecutor 在 pkg/executor.py（execute/confirm/reject）；确认卡片数据结构为该文件内 card 字段（tool_name/title/summary/affected）；只读示例工具 member_profile_get 与 knowledge_search、内部写入示例工具 lead_followup_create（pkg/registry.py 定义 + pkg/executor.py 执行）；单元测试 tests/ 五个文件 40 条；README.md 含运行方法、判定规则表与依赖对接点。

E2 原文（质量要求：规则被改坏时测试必须变红，且不许把坏代码留在交付件里）
判定方式：20 处关键规则逐个改坏，每轮跑全量业务测试必须变红；三类结果分开计（CAUGHT 抓到 / MISSED 仍全绿 / INVALID 锚点没命中）。所有变异只在系统临时目录的副本里做，每处跑完立刻用原件覆盖回去并断言 sha256 与原件相同，交付树全程只读、跑完再比对一次指纹；打包环节另设闸门，源树出现任何被改坏的写法即拒绝打包并报编号，闸门自身另有 20 条逐条注入被拒 + 「闸门被改瞎时会放行」的反证 + 排除规则不误伤 __init__.py + PII 扫描器每条规则各一条样例必须命中的自测。
复核命令：python tools/mutate.py ; python tools/selftest_gate.py
实际输出原文：变异 20 处：CAUGHT 20，MISSED 0，INVALID 0；「交付树未被改动 PASS | 13 个文件 sha256 一致」。GATE SELFTEST PASS（0 项失败），含 20 条逐条注入被拒（residue=1）。

【一键复跑】

复核命令：python verify.py --strict
实际输出原文（Windows 11 / Python 3.11.7，从交付 zip 解压到全新目录后运行）：
[PASS] AC1 无权限调只读工具：报错且下游 0 次  7 passed
[PASS] AC2 internal_write 确认前后行为与复核入队  8 passed
[PASS] AC3 第 6 次工具调用被拒 + 参数纠正/超时  8 passed
[PASS] AC4 回传模型的内容只有占位符  9 passed
[PASS] AC5 契约/边界/错误码  8 passed
[PASS] AC6 全量测试  40 passed
[PASS] AC6.1 分项之和 == 全量  7 + 8 + 8 + 9 + 8 = 40 / 全量 40
[PASS] AC7 变异自测  CAUGHT 20 / MISSED 0 / INVALID 0
[PASS] AC8 包内无真实个人信息/客户名称  scanned=20 hits=0
[PASS] AC9 打包闸门与扫描器自测  GATE SELFTEST PASS（0 项失败）
[PASS] AC10 打包幂等（同平台连打两次同 sha256）  两次一致
SUMMARY 11/11 PASS | SKIP 0（未真跑，不计入通过）

实际输出原文（Ubuntu 22.04 / Python 3.12.3，git clone 后运行，同 docs/verify_ubuntu.log；767 字节，sha256 7817efd2…，与验证机上 sha256sum 的结果逐位相同）：
[PASS] AC1 无权限调只读工具：报错且下游 0 次  7 passed
[PASS] AC2 internal_write 确认前后行为与复核入队  8 passed
[PASS] AC3 第 6 次工具调用被拒 + 参数纠正/超时  8 passed
[PASS] AC4 回传模型的内容只有占位符  9 passed
[PASS] AC5 契约/边界/错误码  8 passed
[PASS] AC6 全量测试  40 passed
[PASS] AC6.1 分项之和 == 全量  7 + 8 + 8 + 9 + 8 = 40 / 全量 40
[PASS] AC7 变异自测  CAUGHT 20 / MISSED 0 / INVALID 0
[PASS] AC8 包内无真实个人信息/客户名称  scanned=21 hits=0
[PASS] AC9 打包闸门与扫描器自测  GATE SELFTEST PASS（0 项失败）
[PASS] AC10 打包幂等（同平台连打两次同 sha256）  两次一致
SUMMARY 11/11 PASS | SKIP 0（未真跑，不计入通过）

跨平台一致性说明：两侧 11 项结论、40 条测试、20 处变异完全一致；SHA256SUMS 内 24 个文件在两侧 sha256sum -c 均 0 条 FAILED。AC8 的 scanned= 在 Windows 是 20、Ubuntu 是 21，这个数随运行产物数量变化、不是契约（契约只有 hits=0）。zip 自身字节不跨平台可比——同一份源码在不同 zlib 实现下 deflate 输出不同，故幂等性只声明同平台连打两次一致（AC10）。

【实现过程中修掉的三个真实缺陷（都是测试自己抓出来的）】

1. **服务账号守卫一度是死代码**：IAM 桩原本只给服务账号 kb:read，于是「不得用服务账号越权读取」那段判断永远走不到——真正拦住它的是「没有 member:read」。变异 M20（删掉守卫）实测 MISSED。修法：给服务账号真实授予 member:read@own（批处理里它确实有读权限），守卫才成为唯一拦截点；改完 M20 CAUGHT，并用「守卫关掉后下游真的被打到 1 次」做了直证。

2. **「已关停/未启用」两条规则被前面检查短路**：原来用 sales 调这几个工具，会先被「角色不可见」拦住，于是这两条规则从未真正触发。改用 admin 后两条才被测到，M16/M17 双双 CAUGHT。

3. **反例夹具本身写错了**：卡号样例写成 4+16=20 位，而正则 `(?<!\d)\d{16,19}(?!\d)` 在 20 位连续数字里找不到任何「前后都不是数字」的窗口，于是这条样例恒不命中——扫描器自测报 SELFTEST FAIL。是样例错不是规则错。另外邮箱的「拼接写法」第一版把第二段写成了完整邮箱，扫描器如实报出 3 处命中，改成在 local-part 中间断开后 hits=0。

【交付件不含客户名称】

工单要求交付物中不出现客户名称。全文以「会员空间平台」「业务员」这类通用描述指代，
tools/pii_scan.py 对整包做手机号/身份证/邮箱/银行卡与禁用词扫描，实测 RESULT scanned=20 hits=0。
该扫描器自带反向自证：每条规则各配一条违规样例必须命中，并配占位/掩码形态不许命中的反证
（fails=0），所以「0 命中」不是靠正则写错换来的。
