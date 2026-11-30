# -*- coding: utf-8 -*-
"""HTTP 入口：【本单范围】⑤ 点名的两个确认接口。

    POST /api/assistant/tool-calls/{id}/confirm
    POST /api/assistant/tool-calls/{id}/reject

三条守卫都在这一层可见，且都由执行器判定（接口不重复实现规则）：
  · 只允许会话本人      -> 403  CONFIRM_NOT_OWNER
  · 10 分钟未处理即过期 -> 410  CONFIRM_EXPIRED
  · 重复决策            -> 409  ALREADY_DECIDED
  · 记录不存在/已软删除 -> 404  TOOL_UNAVAILABLE

身份来自 Authorization: Bearer <token>，由 S2-IAM 桩解析；缺失或无效一律 401。
真实对接点：把 iam_stub.resolve_token 换成 IAM 的 /introspect。
"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from fastapi import Body, FastAPI, Header, HTTPException          # noqa: E402
from fastapi.responses import JSONResponse                        # noqa: E402

import engine as E                                                # noqa: E402
import executor as EX                                             # noqa: E402
import iam_stub as IAM                                            # noqa: E402

# 错误码 -> HTTP 状态。只在这一处映射，测试与文档都从这里读。
ERROR_STATUS = {
    E.E_CONFIRM_NOT_OWNER: 403,
    E.E_CONFIRM_EXPIRED: 410,
    E.E_ALREADY_DECIDED: 409,
    E.E_TOOL_UNAVAILABLE: 404,
}
DEFAULT_ERROR_STATUS = 400


def status_of(error_code: str | None) -> int:
    if not error_code:
        return 200
    return ERROR_STATUS.get(error_code, DEFAULT_ERROR_STATUS)


def user_from_authorization(authorization: str | None):
    """从 Bearer token 解析会话。空 token 与无效 token 都是 401，不区分。"""
    raw = (authorization or "").strip()
    token = raw[7:] if raw[:7].lower() == "bearer " else ""
    info = IAM.resolve_token(token) if token else None
    if info is None:
        raise HTTPException(status_code=401, detail={
            "ok": False, "error": "UNAUTHENTICATED",
            "message": "缺少或无效的 Bearer token。"})
    return EX.User(info["user_id"], info["role"], info["session_id"],
                   info.get("display_name", ""))


def create_app(executor=None) -> FastAPI:
    app = FastAPI(title="assistant tool-call confirm api", version="1.1.0")
    ex = executor or EX.default_executor()

    def _decide(call_id: str, user, approve: bool):
        out = ex.confirm(call_id, user) if approve else ex.reject(call_id, user)
        code = status_of(out.get("error"))
        if code == 200:
            return JSONResponse(status_code=200, content=out)
        return JSONResponse(status_code=code, content=out)

    @app.post("/api/assistant/tool-calls/{call_id}/confirm")
    def confirm_tool_call(call_id: str,
                          authorization: str | None = Header(default=None),
                          body: dict | None = Body(default=None)):
        user = user_from_authorization(authorization)
        return _decide(call_id, user, approve=True)

    @app.post("/api/assistant/tool-calls/{call_id}/reject")
    def reject_tool_call(call_id: str,
                         authorization: str | None = Header(default=None),
                         body: dict | None = Body(default=None)):
        user = user_from_authorization(authorization)
        return _decide(call_id, user, approve=False)

    return app


app = create_app()
