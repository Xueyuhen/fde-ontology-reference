"""
Agent 接入层：把本体能力封装成可发现、可治理、可审计的工具。
- 外部 Agent：读取 /api/agent/manifest，调用 /api/agent/tools/invoke。
- 页面控制台：调用 /api/agent/chat，本地离线规划器或 OpenAI 兼容 LLM 通过同一工具层完成任务。
"""

import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

from lineage import get_instance_lineage, get_lineage_graph
from ontology import (
    ACTIONS,
    SAVED_OBJECT_SETS,
    ROLES,
    TEAM_MEMBERS,
    ActionError,
    _effective_object_types,
    get_conn,
    get_object,
    invoke_action,
    list_approval_requests,
    list_audit_logs,
    ontology_metadata,
    query_objects,
    traverse_link,
)
from pipeline import DB_PATH

AGENT_NAME = "foundry-ontology-fde-agent"
AGENT_PROTOCOL = "ontology-tools/1.0"

_FILTER_ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "property": {"type": "string", "description": "目标对象类型中已定义的属性名"},
        "op": {
            "type": "string",
            "enum": ["eq", "ne", "lt", "lte", "gt", "gte", "contains", "in", "is_null", "not_null"],
        },
        "value": {"description": "过滤值；is_null / not_null 时省略"},
    },
    "required": ["property", "op"],
}

TOOL_DEFINITIONS = [
    {
        "name": "ontology_get_schema",
        "description": "获取本体的对象类型、属性、关系类型、动作定义、角色和团队成员。规划查询或动作前应先了解该结构。",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "objects_query",
        "description": "按白名单属性与操作符查询对象集合，或使用共享 Saved Object Set（如 high_risk_unassigned、high_value_active、pending_approvals），禁止任意 SQL。",
        "parameters": {
            "type": "object",
            "properties": {
                "object_type": {"type": "string", "enum": list(_effective_object_types().keys())},
                "filters": {"type": "array", "items": _FILTER_ITEM_SCHEMA},
                "saved_set": {"type": "string", "enum": list(SAVED_OBJECT_SETS.keys())},
                "sort_by": {"type": "string"},
                "sort_dir": {"type": "string", "enum": ["asc", "desc"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                "offset": {"type": "integer", "minimum": 0},
            },
            "required": ["object_type"],
        },
    },
    {
        "name": "objects_get",
        "description": "按对象类型与主键读取一个对象。",
        "parameters": {
            "type": "object",
            "properties": {
                "object_type": {"type": "string", "enum": list(_effective_object_types().keys())},
                "object_id": {"type": "string"},
            },
            "required": ["object_type", "object_id"],
        },
    },
    {
        "name": "links_traverse",
        "description": "沿已注册的 Link Type 双向遍历关系（CustomerOrders / EmployeeAssignedOrders / FacilityOrders / OrderApprovalRequests）。",
        "parameters": {
            "type": "object",
            "properties": {
                "link_name": {"type": "string"},
                "object_type": {"type": "string", "enum": list(_effective_object_types().keys())},
                "object_id": {"type": "string", "description": "起始对象主键"},
            },
            "required": ["link_name", "object_type", "object_id"],
        },
    },
    {
        "name": "actions_invoke",
        "description": "通过 Ontology Action 修改对象或提交/处理审批。高价值订单（≥$3,000）关闭需先 request_close_order，再由其他 Approver 调用 approve_request。",
        "parameters": {
            "type": "object",
            "properties": {
                "action_type": {"type": "string", "enum": list(ACTIONS.keys())},
                "order_id": {"type": "string"},
                "new_assignee": {"type": "string"},
                "reason": {"type": "string"},
                "approval_id": {"type": "string"},
                "decision_comment": {"type": "string"},
                "decision": {"type": "string", "enum": ["approve", "reject"]},
                "object_type": {"type": "string"},
                "property_name": {"type": "string"},
                "label": {"type": "string"},
                "property_type": {"type": "string"},
                "description": {"type": "string"},
                "proposal_id": {"type": "string"},
            },
            "required": ["action_type"],
        },
    },
    {
        "name": "approvals_query",
        "description": "查询业务审批单（ApprovalRequest），可按 pending / approved / rejected 过滤。",
        "parameters": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["pending", "approved", "rejected"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
        },
    },
    {
        "name": "lineage_query",
        "description": "查询本体血缘：不传参数返回全局架构血缘；传 object_type + object_id 返回实例级血缘与变更历史；传 property_name 返回字段级血缘。",
        "parameters": {
            "type": "object",
            "properties": {
                "object_type": {"type": "string"},
                "object_id": {"type": "string"},
                "property_name": {"type": "string"},
            },
        },
    },
    {
        "name": "audit_query",
        "description": "查询 Action 审计日志，可按订单 ID 过滤，用于回答谁对订单执行过什么操作。",
        "parameters": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
        },
    },
]


LLM_CONFIG_PATH = os.path.join(os.path.dirname(DB_PATH), "agent.local.json")


def _load_llm_config():
    cfg = {}
    if os.path.exists(LLM_CONFIG_PATH):
        try:
            with open(LLM_CONFIG_PATH, encoding="utf-8") as f:
                cfg = json.load(f)
        except (OSError, json.JSONDecodeError):
            cfg = {}
    return {
        "base_url": os.environ.get("AGENT_LLM_BASE_URL") or cfg.get("api_base") or cfg.get("base_url"),
        "api_key": os.environ.get("AGENT_LLM_API_KEY") or cfg.get("api_key"),
        "model": os.environ.get("AGENT_LLM_MODEL") or cfg.get("model"),
        "provider": os.environ.get("AGENT_LLM_PROVIDER") or cfg.get("provider") or "openai-compatible",
    }


def get_agent_runtime_status():
    cfg = _load_llm_config()
    configured = bool(cfg["base_url"] and cfg["api_key"] and cfg["model"])
    return {
        "mode": "llm" if configured else "offline",
        "model": cfg["model"] if configured else "local-rule-planner",
        "provider": cfg["provider"] if configured else None,
        "llm_configured": configured,
    }


def get_agent_manifest():
    return {
        "name": AGENT_NAME,
        "protocol": AGENT_PROTOCOL,
        "semantic_model": ontology_metadata(),
        "tools": TOOL_DEFINITIONS,
        "openai_tools": [{"type": "function", "function": t} for t in TOOL_DEFINITIONS],
        "security": {
            "raw_sql_allowed": False,
            "read_roles": list(ROLES.keys()),
            "action_roles": [k for k, v in ROLES.items() if v["can_invoke_actions"]],
            "audit": "所有工具调用写入 agent_tool_log；所有 Action 写入 action_audit_log",
        },
        "runtime": get_agent_runtime_status(),
        "endpoints": {
            "manifest": "GET /api/agent/manifest",
            "invoke_tool": "POST /api/agent/tools/invoke",
            "chat": "POST /api/agent/chat",
            "tool_logs": "GET /api/agent/tool-logs",
        },
    }


def _tool_summary(tool_name, result):
    if tool_name == "ontology_get_schema":
        return "返回本体语义模型"
    if tool_name == "objects_query":
        return f"命中 {result['total']} 个 {result['object_type']}，本页返回 {len(result['rows'])} 条"
    if tool_name == "objects_get":
        return f"读取 {result['object_type']} 对象成功"
    if tool_name == "links_traverse":
        return f"沿 {result['direction']} 遍历，返回 {result['count']} 个关联对象"
    if tool_name == "actions_invoke":
        return result["message"]
    if tool_name == "audit_query":
        return f"返回 {len(result['logs'])} 条审计日志"
    if tool_name == "approvals_query":
        return f"返回 {len(result['requests'])} 条审批单"
    if tool_name == "lineage_query":
        return "返回血缘信息"
    return "执行完成"


def invoke_tool(tool_name, arguments=None, actor="external-agent", role="fulfillment_manager", db_path=DB_PATH):
    """外部 Agent 与内部运行时共用的唯一工具入口。"""
    started = time.perf_counter()
    db_path = db_path or DB_PATH
    args = arguments or {}
    actor = str(actor or "external-agent")[:80]
    outcome = "SUCCESS"
    message = ""

    try:
        if not isinstance(args, dict):
            raise ActionError("INVALID_ARGUMENT", "工具参数必须是 JSON 对象")
        if role not in ROLES:
            raise ActionError("UNKNOWN_ROLE", f"未知角色: {role}")

        if tool_name == "ontology_get_schema":
            result = {**ontology_metadata(), "team_members": TEAM_MEMBERS}
        elif tool_name == "objects_query":
            result = query_objects(
                args.get("object_type"),
                filters=args.get("filters"),
                sort_by=args.get("sort_by"),
                sort_dir=args.get("sort_dir", "asc"),
                limit=args.get("limit", 50),
                offset=args.get("offset", 0),
                saved_set=args.get("saved_set"),
                db_path=db_path,
            )
        elif tool_name == "objects_get":
            obj = get_object(args.get("object_type"), args.get("object_id"), db_path)
            if obj is None:
                raise ActionError("NOT_FOUND", f"对象不存在: {args.get('object_type')} / {args.get('object_id')}")
            result = {"object_type": args["object_type"], "object": obj}
        elif tool_name == "links_traverse":
            result = traverse_link(
                args.get("link_name"), args.get("object_type"), args.get("object_id"), db_path
            )
        elif tool_name == "actions_invoke":
            allowed_keys = (
                "action_type", "order_id", "new_assignee", "reason", "approval_id",
                "decision_comment", "decision", "object_type", "property_name",
                "label", "property_type", "description", "proposal_id",
            )
            result = invoke_action(
                **{k: args.get(k) for k in allowed_keys},
                actor=actor,
                role=role,
                db_path=db_path,
            )
        elif tool_name == "approvals_query":
            result = {"requests": list_approval_requests(status=args.get("status"), limit=args.get("limit", 50), db_path=db_path)}
        elif tool_name == "lineage_query":
            if args.get("object_type") and args.get("object_id"):
                inst = get_instance_lineage(args["object_type"], args["object_id"], db_path)
                if inst is None:
                    raise ActionError("NOT_FOUND", "目标对象不存在")
                result = inst
            else:
                graph = get_lineage_graph()
                if args.get("property_name"):
                    key = args["property_name"] if "." in args["property_name"] else f"{args.get('object_type', 'Order')}.{args['property_name']}"
                    result = {"property": key, "lineage": graph["field_lineage"].get(key, "暂无字段级映射")}
                else:
                    result = {"stats": graph["stats"], "version": graph["version"], "nodes": graph["nodes"], "edges": graph["edges"]}
        elif tool_name == "audit_query":
            result = {
                "logs": list_audit_logs(
                    limit=args.get("limit", 50), object_id=args.get("object_id"), db_path=db_path
                )
            }
        else:
            raise ActionError("UNKNOWN_TOOL", f"未注册的工具: {tool_name}")

        message = _tool_summary(tool_name, result)
        return result

    except ActionError as e:
        outcome = "REJECTED"
        message = e.message
        raise
    except Exception as e:
        outcome = "ERROR"
        message = str(e)
        raise ActionError("TOOL_ERROR", message)
    finally:
        duration_ms = int((time.perf_counter() - started) * 1000)
        with get_conn(db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS agent_tool_log (
                    tool_call_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    role TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    arguments TEXT,
                    outcome TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL,
                    message TEXT NOT NULL
                )
            """)
            conn.execute(
                "INSERT INTO agent_tool_log VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(uuid.uuid4()),
                    datetime.now(timezone.utc).isoformat(),
                    actor,
                    role,
                    str(tool_name),
                    json.dumps(args, ensure_ascii=False, default=str),
                    outcome,
                    duration_ms,
                    message,
                ),
            )


def list_tool_logs(limit=50, db_path=DB_PATH):
    limit = max(1, min(int(limit), 200))
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM agent_tool_log ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def _extract_identifier(text, label, allow_generic=True):
    m = re.search(rf"{label}\s*[:：#]?\s*([A-Za-z0-9][A-Za-z0-9-]{{10,}})", text)
    if m:
        return m.group(1)
    if allow_generic:
        for token in re.findall(r"\b[A-Za-z0-9][A-Za-z0-9-]{14,}\b", text):
            if token.count("-") >= 2:
                return token
    return None


def _update_context(context, tool_name, args, result):
    if not isinstance(result, dict) or result.get("ok") is False:
        return
    if tool_name == "objects_get":
        obj = result.get("object", {})
        if args.get("object_type") == "Order":
            context["last_order_id"] = obj.get("order_id")
        elif args.get("object_type") == "Customer":
            context["last_customer_id"] = obj.get("consolidated_customer_id")
        elif args.get("object_type") == "ApprovalRequest":
            context["last_approval_id"] = obj.get("approval_id")
            context["last_order_id"] = obj.get("target_order_id")
    elif tool_name == "objects_query":
        rows = result.get("rows", [])
        if args.get("object_type") == "Order":
            context["last_order_ids"] = [r["order_id"] for r in rows]
            if rows:
                context["last_order_id"] = rows[0]["order_id"]
            context["last_query"] = {
                "object_type": "Order",
                "filters": args.get("filters") or [],
                "total": result.get("total", 0),
            }
        elif args.get("object_type") == "Customer" and rows:
            context["last_customer_id"] = rows[0].get("consolidated_customer_id")
        elif args.get("object_type") == "ApprovalRequest" and rows:
            context["last_approval_id"] = rows[0].get("approval_id")
            context["last_order_id"] = rows[0].get("target_order_id")
    elif tool_name == "links_traverse":
        if result.get("direction") == "Order -> Customer" and result.get("objects"):
            context["last_order_id"] = result["from"]["order_id"]
            context["last_customer_id"] = result["objects"][0].get("consolidated_customer_id")
        elif result.get("direction") == "Customer -> Order":
            context["last_customer_id"] = result["from"].get("consolidated_customer_id")
            if result.get("objects"):
                context["last_order_id"] = result["objects"][0].get("order_id")
    elif tool_name == "actions_invoke":
        if args.get("order_id"):
            context["last_order_id"] = args.get("order_id")
        if result.get("approval_id"):
            context["last_approval_id"] = result["approval_id"]
        elif args.get("approval_id"):
            context["last_approval_id"] = args["approval_id"]
    elif tool_name == "approvals_query" and result.get("requests"):
        context["last_approval_id"] = result["requests"][0]["approval_id"]
        context["last_order_id"] = result["requests"][0]["target_order_id"]


def _chat_offline(message, role, actor, context, db_path):
    trace = []

    def run(tool_name, args):
        started = time.perf_counter()
        try:
            result = invoke_tool(tool_name, args, actor=actor, role=role, db_path=db_path)
            trace.append({
                "tool": tool_name,
                "arguments": args,
                "outcome": "SUCCESS",
                "duration_ms": int((time.perf_counter() - started) * 1000),
                "result": result,
            })
            _update_context(context, tool_name, args, result)
            return result
        except ActionError as e:
            trace.append({
                "tool": tool_name,
                "arguments": args,
                "outcome": "REJECTED",
                "duration_ms": int((time.perf_counter() - started) * 1000),
                "code": e.code,
                "error": e.message,
            })
            return {"ok": False, "code": e.code, "error": e.message}

    explicit_order_id = _extract_identifier(message, "订单")
    if not explicit_order_id and any(k in message for k in ("第一个", "第一条", "首个", "首条", "第1个", "第1条")):
        ids = context.get("last_order_ids") or []
        explicit_order_id = ids[0] if ids else None
    order_id = explicit_order_id or context.get("selected_order_id") or context.get("last_order_id")
    customer_id = _extract_identifier(message, "客户", allow_generic=False) or context.get("last_customer_id")
    assignee = next((m["name"] for m in TEAM_MEMBERS if m["name"] in message), None)
    target_match = re.search(r"(?:指派给|分配给|转派给)\s*([^\s，。,.]+(?:\s+[A-Za-z]+)?)", message)
    target_assignee = assignee or (target_match.group(1).strip() if target_match else None)

    is_unassigned_query = any(k in message for k in ("未指派", "未分配", "无人认领", "无负责人", "没有负责人"))
    is_relationship_query = (
        "属于" in message
        or "哪个客户" in message
        or "所属客户" in message
        or "谁" in message
        or ("客户" in message and ("多少" in message or "订单" in message) and not is_unassigned_query)
    )
    is_reassign_action = (
        "转派" in message
        or "改派" in message
        or (not is_unassigned_query and ("指派给" in message or "分配给" in message))
        or (not is_unassigned_query and "把" in message and "指派" in message)
    )
    is_close_action = (
        "闭环" in message
        or ("把" in message and "关闭" in message)
        or message.strip().startswith(("关闭", "请关闭", "帮我关闭"))
    )

    if any(k in message for k in ("能做什么", "有哪些工具", "帮助", "help", "本体结构", "schema")):
        schema = run("ontology_get_schema", {})
        answer = (
            "我是基于本体工具运行的 FDE Agent。我可以：\n"
            "- 查询未指派、open/assigned/closed、即将到期或指定负责人的订单；\n"
            "- 沿 CustomerOrders 双向遍历：订单 → 所属客户、客户 → 全部订单；\n"
            "- 引用上下文（如“把第一个订单转派给 Alex Rivera”），并通过受治理的 Action 写回。"
        )
        return {"mode": "offline", "answer": answer, "trace": trace, "context": context}

    if is_reassign_action:
        if not order_id or not target_assignee:
            return {
                "mode": "offline",
                "answer": "转派需要明确的订单 ID 和在职负责人。例如：把订单 <order_id> 转派给 Alex Rivera。",
                "trace": trace,
                "context": context,
            }
        res = run("actions_invoke", {"action_type": "reassign_order", "order_id": order_id, "new_assignee": target_assignee})
        answer = res["message"] if res.get("ok") else f"转派被拒绝：{res['error']}"
        return {"mode": "offline", "answer": answer, "trace": trace, "context": context}

    approval_id = _extract_identifier(message, "审批", allow_generic=False) or context.get("last_approval_id")

    if any(k in message for k in ("待审批", "审批列表", "有哪些审批", "审批单有哪些")):
        res = run("approvals_query", {"status": "pending"})
        reqs = res.get("requests", [])
        lines = [f"- {r['approval_id'][:8]}｜{r['title']}｜申请人：{r['requester']}" for r in reqs[:5]]
        answer = f"当前共有 {len(reqs)} 条待审批申请：\n" + "\n".join(lines) if reqs else "当前没有待审批申请。"
        return {"mode": "offline", "answer": answer, "trace": trace, "context": context}

    if any(k in message for k in ("申请关闭", "提交关闭审批", "提交审批")) and order_id:
        res = run("actions_invoke", {"action_type": "request_close_order", "order_id": order_id, "reason": "离线控制台提交关闭审批"})
        answer = res["message"] if res.get("ok") else f"提交失败：{res['error']}"
        return {"mode": "offline", "answer": answer, "trace": trace, "context": context}

    if any(k in message for k in ("批准", "同意审批", "通过审批", "驳回", "拒绝审批")) and approval_id:
        act = "reject_request" if any(k in message for k in ("驳回", "拒绝")) else "approve_request"
        res = run("actions_invoke", {"action_type": act, "approval_id": approval_id, "decision_comment": "控制台审批"})
        answer = res["message"] if res.get("ok") else f"审批被拒绝：{res['error']}"
        return {"mode": "offline", "answer": answer, "trace": trace, "context": context}

    if "血缘" in message:
        if order_id and "订单" in message:
            res = run("lineage_query", {"object_type": "Order", "object_id": order_id})
            if res.get("ok") is False:
                answer = f"查询失败：{res['error']}"
            else:
                answer = f"订单 {res['title']} 的实例血缘：\n" + "\n".join(f"- {s['stage']}：{s['detail']}" for s in res["steps"])
        else:
            res = run("lineage_query", {})
            st = res["stats"]
            answer = f"全局血缘已就绪：{st['sources']} 个数据源 → {st['datasets']} 个数据集 → {st['object_types']} 类对象（{st['link_types']} 类关系）→ {st['actions']} 个治理动作。可前往“血缘图谱”视图查看可视化拓扑。"
        return {"mode": "offline", "answer": answer, "trace": trace, "context": context}

    if is_close_action and order_id:
        res = run("actions_invoke", {"action_type": "close_order", "order_id": order_id})
        answer = res["message"] if res.get("ok") else f"关闭被拒绝：{res['error']}"
        return {"mode": "offline", "answer": answer, "trace": trace, "context": context}

    lower_msg = message.lower()
    status_word = re.search(r"\b(open|assigned|closed)\b", lower_msg)
    is_order_query = (
        is_unassigned_query
        or any(k in message for k in ("高危", "风险", "到期", "逾期", "待分配", "已分配", "已关闭", "未关闭"))
        or status_word is not None
        or ("订单" in message and any(k in message for k in ("查询", "查找", "哪些", "列表", "所有", "多少")))
    )
    if not is_relationship_query and is_order_query:
        filters = []
        has_status_filter = False
        if status_word:
            filters.append({"property": "status", "op": "eq", "value": status_word.group(1)})
            has_status_filter = True
        elif "待分配" in message:
            filters.append({"property": "status", "op": "eq", "value": "open"})
            has_status_filter = True
        elif "已分配" in message:
            filters.append({"property": "status", "op": "eq", "value": "assigned"})
            has_status_filter = True
        elif "已关闭" in message:
            filters.append({"property": "status", "op": "eq", "value": "closed"})
            has_status_filter = True
        elif "未关闭" in message:
            filters.append({"property": "status", "op": "ne", "value": "closed"})
            has_status_filter = True

        if is_unassigned_query:
            filters.append({"property": "assignee", "op": "is_null"})
        if any(k in message for k in ("高危", "风险", "7天", "7 天", "到期", "逾期")):
            filters.append({"property": "days_until_due", "op": "lte", "value": 7})
            if not has_status_filter:
                filters.append({"property": "status", "op": "ne", "value": "closed"})
        if assignee and not is_reassign_action and not is_unassigned_query:
            filters.append({"property": "assignee", "op": "eq", "value": assignee})

        res = run("objects_query", {"object_type": "Order", "filters": filters, "sort_by": "days_until_due", "limit": 10})
        rows = res.get("rows", [])
        if not rows:
            answer = "没有找到符合条件的订单。"
        else:
            lines = [f"- {r['item_name']}｜{r['customer_name']}｜{r['days_until_due']} 天到期｜负责人：{r['assignee'] or '未分配'}" for r in rows[:5]]
            answer = f"共找到 {res['total']} 笔符合条件的订单，以下展示前 {min(5, len(rows))} 笔：\n" + "\n".join(lines)
        return {"mode": "offline", "answer": answer, "trace": trace, "context": context}

    if order_id and ("属于" in message or "哪个客户" in message or "所属客户" in message or "谁" in message):
        res = run("links_traverse", {"link_name": "CustomerOrders", "object_type": "Order", "object_id": order_id})
        if res.get("ok") is False:
            answer = f"查询失败：{res['error']}"
        elif res["objects"]:
            c = res["objects"][0]
            answer = f"订单 {order_id} 属于客户 {c['customer_name']}（Customer ID: {c['consolidated_customer_id']}）。该关联由 CustomerOrders Link Type 解析。"
        else:
            answer = "该订单没有关联到客户。"
        return {"mode": "offline", "answer": answer, "trace": trace, "context": context}

    if "客户" in message and ("订单" in message or "多少" in message) and customer_id:
        link = run("links_traverse", {"link_name": "CustomerOrders", "object_type": "Customer", "object_id": customer_id})
        if link.get("ok") is False:
            answer = f"查询失败：{link['error']}"
        else:
            orders = link["objects"]
            active = [o for o in orders if o["status"] != "closed"]
            sample = "、".join(o["item_name"] for o in orders[:3]) or "无"
            answer = f"客户 {link['from']['customer_name']} 共有 {len(orders)} 笔订单，其中未关闭 {len(active)} 笔。示例商品：{sample}。"
        return {"mode": "offline", "answer": answer, "trace": trace, "context": context}

    if order_id:
        res = run("objects_get", {"object_type": "Order", "object_id": order_id})
        if res.get("ok") is False:
            answer = f"查询失败：{res['error']}"
        else:
            o = res["object"]
            answer = f"订单 {o['item_name']}：状态 {o['status']}，负责人 {o['assignee'] or '未分配'}，距到期 {o['days_until_due']} 天，客户 {o['customer_name']}。"
        return {"mode": "offline", "answer": answer, "trace": trace, "context": context}

    run("ontology_get_schema", {})
    answer = (
        "我可以通过本体工具回答这些问题：\n"
        "1. 订单 <order_id> 属于哪个客户？\n"
        "2. 这个客户有多少订单？\n"
        "3. 7 天内到期且无人认领的高危订单有哪些？\n"
        "4. 把订单 <order_id> 转派给 Alex Rivera。\n"
        "5. 关闭订单 <order_id>。"
    )
    return {"mode": "offline", "answer": answer, "trace": trace, "context": context}


def _chat_llm(message, role, actor, context, db_path):
    cfg = _load_llm_config()
    if not (cfg["base_url"] and cfg["api_key"] and cfg["model"]):
        raise ActionError("LLM_NOT_CONFIGURED", "未配置 LLM 接口")
    base_url = cfg["base_url"].rstrip("/")
    api_key = cfg["api_key"]
    model = cfg["model"]
    schema = ontology_metadata()
    system_prompt = (
        "你是企业 FDE 本体 Agent。只能使用提供的工具查询或修改业务对象，不得编造数据或 SQL。"
        "查询关系时使用 links_traverse，不要根据名称猜测关联。"
        "只有用户明确要求写回时才调用 actions_invoke；被拒绝时如实解释权限或 Guardrail。"
        f"当前用户角色: {role}。会话上下文: {json.dumps(context, ensure_ascii=False)}。"
        f"本体结构: {json.dumps(schema, ensure_ascii=False)}"
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": message},
    ]
    trace = []

    for _ in range(6):
        payload = {
            "model": model,
            "messages": messages,
            "tools": [{"type": "function", "function": t} for t in TOOL_DEFINITIONS],
            "tool_choice": "auto",
            "temperature": 0,
        }
        req = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")[:500]
            raise ActionError("LLM_ERROR", f"LLM 接口返回 {e.code}: {detail}")
        except urllib.error.URLError as e:
            raise ActionError("LLM_ERROR", f"无法连接 LLM 接口: {e.reason}")

        choice = (data.get("choices") or [{}])[0]
        assistant = choice.get("message") or {}
        messages.append(assistant)
        tool_calls = assistant.get("tool_calls") or []
        if not tool_calls:
            return {
                "mode": "llm",
                "answer": assistant.get("content") or "模型未返回内容。",
                "trace": trace,
                "context": context,
            }

        for tc in tool_calls:
            fn = tc.get("function") or {}
            name = fn.get("name")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            started = time.perf_counter()
            try:
                result = invoke_tool(name, args, actor=actor, role=role, db_path=db_path)
                trace.append({
                    "tool": name,
                    "arguments": args,
                    "outcome": "SUCCESS",
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                    "result": result,
                })
                _update_context(context, name, args, result)
            except ActionError as e:
                result = {"ok": False, "code": e.code, "error": e.message}
                trace.append({
                    "tool": name,
                    "arguments": args,
                    "outcome": "REJECTED",
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                    "code": e.code,
                    "error": e.message,
                })
            messages.append({
                "role": "tool",
                "tool_call_id": tc.get("id"),
                "content": json.dumps(result, ensure_ascii=False)[:16000],
            })

    return {
        "mode": "llm",
        "answer": "工具调用轮次已达上限，请缩小问题范围后重试。",
        "trace": trace,
        "context": context,
    }


def chat(message, role="fulfillment_manager", actor="local-agent", context=None, db_path=DB_PATH):
    message = (message or "").strip()
    if not message:
        raise ActionError("INVALID_ARGUMENT", "消息不能为空")
    if len(message) > 4000:
        raise ActionError("INVALID_ARGUMENT", "消息长度不能超过 4000 字符")
    if role not in ROLES:
        raise ActionError("UNKNOWN_ROLE", f"未知角色: {role}")
    context = dict(context or {})
    db_path = db_path or DB_PATH
    if get_agent_runtime_status()["llm_configured"]:
        try:
            return _chat_llm(message, role, actor, context, db_path)
        except ActionError as e:
            if e.code not in ("LLM_ERROR", "LLM_NOT_CONFIGURED"):
                raise
            fallback = _chat_offline(message, role, actor, context, db_path)
            fallback["mode"] = "offline-fallback"
            fallback["warning"] = f"LLM 调用失败，已降级为本地离线规划器：{e.message}"
            return fallback
    return _chat_offline(message, role, actor, context, db_path)
