"""
Part 2 & Part 4 · 本体层 (对应 Palantir Foundry: Ontology Manager + Actions + Approvals)
包含：
  1. 5 类 Object Type（Order / Customer / Employee / Facility / ApprovalRequest）与派生属性。
  2. 4 类 Link Type（客户、负责人、履约中心、订单审批单）。
  3. 共享 Object Set（命名筛选集合，供 Workshop 与 Agent 复用）。
  4. 受治理 Actions：直接动作 + 高价值订单审批流（职责分离、批准时二次校验、前后值审计）。
  5. Schema Proposal：本体模型变更提案与管理员审批合并（模拟 Ontology Branch）。
"""

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone

from pipeline import DB_PATH, OUTPUT_DIR

SCHEMA_OVERLAY_PATH = os.path.join(OUTPUT_DIR, "ontology_overlay.json")
HIGH_VALUE_THRESHOLD = 3000.0

OBJECT_TYPES = {
    "Order": {
        "backing_dataset": "dataset_all_orders",
        "object_table": "obj_order",
        "primary_key": "order_id",
        "title_property": "item_name",
        "description": "客户下达的一笔采购订单（一行对应一个订单对象）",
        "properties": [
            {"name": "order_id", "label": "Order ID", "type": "string"},
            {"name": "item_name", "label": "Item Name", "type": "string"},
            {"name": "customer_name", "label": "Customer Name", "type": "string"},
            {"name": "status", "label": "Status", "type": "enum(open/assigned/closed)"},
            {"name": "assignee", "label": "Assignee", "type": "string"},
            {"name": "days_until_due", "label": "Days Until Due", "type": "integer"},
            {"name": "order_due_date", "label": "Order Due Date", "type": "date"},
            {"name": "quantity", "label": "Quantity", "type": "integer"},
            {"name": "unit_price", "label": "Unit Price", "type": "double"},
            {"name": "source_system", "label": "Source System", "type": "string"},
            {"name": "facility_id", "label": "Facility ID", "type": "string"},
            {"name": "assignee_employee_id", "label": "Assignee Employee ID", "type": "string"},
            {"name": "total_amount", "label": "Total Amount", "type": "double", "derived": True, "expression": "quantity * unit_price"},
            {
                "name": "risk_level",
                "label": "Risk Level",
                "type": "enum(none/overdue/high/medium/low)",
                "derived": True,
                "expression": "closed→none; <0d→overdue; ≤7d→high; ≤30d→medium; else low",
            },
        ],
    },
    "Customer": {
        "backing_dataset": "dataset_customers",
        "object_table": "obj_customer",
        "primary_key": "consolidated_customer_id",
        "title_property": "customer_name",
        "description": "跨两套系统对齐后的统一客户",
        "properties": [
            {"name": "consolidated_customer_id", "label": "Customer ID", "type": "string"},
            {"name": "customer_name", "label": "Customer Name", "type": "string"},
            {"name": "officegoods_customer_id", "label": "OfficeGoods ID", "type": "string"},
            {"name": "bureau_customer_id", "label": "Bureau ID", "type": "string"},
        ],
    },
    "Employee": {
        "backing_dataset": "dataset_employees",
        "object_table": "obj_employee",
        "primary_key": "employee_id",
        "title_property": "name",
        "description": "履约团队成员，承接订单转派并作为审批职责分离的主体",
        "properties": [
            {"name": "employee_id", "label": "Employee ID", "type": "string"},
            {"name": "name", "label": "Name", "type": "string"},
            {"name": "role", "label": "Role", "type": "string"},
            {"name": "active", "label": "Active", "type": "boolean"},
            {"name": "home_facility_id", "label": "Home Facility", "type": "string"},
        ],
    },
    "Facility": {
        "backing_dataset": "dataset_facilities",
        "object_table": "obj_facility",
        "primary_key": "facility_id",
        "title_property": "facility_name",
        "description": "订单履约中心，按来源系统在管道中归属",
        "properties": [
            {"name": "facility_id", "label": "Facility ID", "type": "string"},
            {"name": "facility_name", "label": "Facility Name", "type": "string"},
            {"name": "region", "label": "Region", "type": "string"},
            {"name": "daily_capacity", "label": "Daily Capacity", "type": "integer"},
        ],
    },
    "ApprovalRequest": {
        "backing_dataset": "ontology_native",
        "object_table": "obj_approval_request",
        "primary_key": "approval_id",
        "title_property": "title",
        "description": "本体原生操作对象：记录高价值订单写回申请的审批状态与职责分离链路",
        "properties": [
            {"name": "approval_id", "label": "Approval ID", "type": "string"},
            {"name": "title", "label": "Title", "type": "string"},
            {"name": "action_type", "label": "Action", "type": "string"},
            {"name": "target_order_id", "label": "Target Order", "type": "string"},
            {"name": "payload", "label": "Payload", "type": "json"},
            {"name": "reason", "label": "Reason", "type": "string"},
            {"name": "status", "label": "Status", "type": "enum(pending/approved/rejected)"},
            {"name": "requester", "label": "Requester", "type": "string"},
            {"name": "requester_role", "label": "Requester Role", "type": "string"},
            {"name": "approver", "label": "Approver", "type": "string"},
            {"name": "decision_comment", "label": "Decision Comment", "type": "string"},
            {"name": "created_at", "label": "Created At", "type": "timestamp"},
            {"name": "decided_at", "label": "Decided At", "type": "timestamp"},
        ],
    },
}

LINK_TYPES = [
    {
        "name": "CustomerOrders",
        "source": "Customer",
        "target": "Order",
        "source_key": "consolidated_customer_id",
        "target_key": "consolidated_customer_id",
        "cardinality": "1:N",
        "foreign_key": "consolidated_customer_id",
        "forward_property": "orders",
        "reverse_property": "customer",
        "description": "一个客户可以拥有多笔订单；每笔订单通过 consolidated_customer_id 归属于一个客户。",
    },
    {
        "name": "EmployeeAssignedOrders",
        "source": "Employee",
        "target": "Order",
        "source_key": "employee_id",
        "target_key": "assignee_employee_id",
        "cardinality": "1:N",
        "foreign_key": "assignee_employee_id",
        "forward_property": "assigned_orders",
        "reverse_property": "assignee_employee",
        "description": "一名员工可负责多笔订单；订单通过 assignee_employee_id 关联到在职员工。",
    },
    {
        "name": "FacilityOrders",
        "source": "Facility",
        "target": "Order",
        "source_key": "facility_id",
        "target_key": "facility_id",
        "cardinality": "1:N",
        "foreign_key": "facility_id",
        "forward_property": "orders",
        "reverse_property": "facility",
        "description": "一个履约中心处理多笔订单；订单在管道中按来源系统映射 facility_id。",
    },
    {
        "name": "OrderApprovalRequests",
        "source": "Order",
        "target": "ApprovalRequest",
        "source_key": "order_id",
        "target_key": "target_order_id",
        "cardinality": "1:N",
        "foreign_key": "target_order_id",
        "forward_property": "approval_requests",
        "reverse_property": "target_order",
        "description": "一笔订单可有多条审批记录；高价值订单关闭前必须存在已通过的审批单。",
    },
]

SAVED_OBJECT_SETS = {
    "high_risk_unassigned": {
        "label": "高危未指派订单",
        "object_type": "Order",
        "filters": [
            {"property": "assignee", "op": "is_null"},
            {"property": "days_until_due", "op": "lte", "value": 7},
            {"property": "status", "op": "ne", "value": "closed"},
        ],
        "description": "7 天内到期且无人认领的未关闭订单，供 Workshop 与 Agent 共享。",
    },
    "high_value_active": {
        "label": "高价值未关闭订单 (≥$3,000)",
        "object_type": "Order",
        "filters": [
            {"property": "total_amount", "op": "gte", "value": HIGH_VALUE_THRESHOLD},
            {"property": "status", "op": "ne", "value": "closed"},
        ],
        "description": "关闭前必须走 ApprovalRequest 审批的高价值订单。",
    },
    "pending_approvals": {
        "label": "待审批申请",
        "object_type": "ApprovalRequest",
        "filters": [{"property": "status", "op": "eq", "value": "pending"}],
        "description": "当前等待审批人处理的全部申请。",
    },
}

ROLES = {
    "viewer": {"label": "只读观察员 (Viewer)", "can_invoke_actions": False, "can_approve": False, "can_review_schema": False},
    "fulfillment_manager": {"label": "履约经理 (Manager)", "can_invoke_actions": True, "can_approve": False, "can_review_schema": False},
    "approver": {"label": "履约主管 (Approver)", "can_invoke_actions": True, "can_approve": True, "can_review_schema": False},
    "ontology_admin": {"label": "本体管理员 (Ontology Admin)", "can_invoke_actions": True, "can_approve": True, "can_review_schema": True},
}

ACTIONS = {
    "reassign_order": {
        "label": "Reassign Order",
        "target": "Order",
        "description": "将订单转派给指定的在职团队成员；open 订单转派后自动变为 assigned",
        "parameters": {
            "order_id": {"type": "string", "required": True, "description": "Order 主键"},
            "new_assignee": {"type": "string", "required": True, "description": "在职团队成员姓名"},
        },
        "guardrails": ["订单必须存在", "已关闭 (closed) 的订单不可转派", "新负责人必须是 active 团队成员"],
    },
    "close_order": {
        "label": "Close Order",
        "target": "Order",
        "description": f"直接关闭低价值订单（金额 < ${HIGH_VALUE_THRESHOLD:,.0f}）；高价值订单须先提交审批",
        "parameters": {"order_id": {"type": "string", "required": True, "description": "Order 主键"}},
        "guardrails": ["订单必须存在", "不能重复关闭", "负责人不能为空", f"金额 ≥ ${HIGH_VALUE_THRESHOLD:,.0f} 时需审批"],
    },
    "request_close_order": {
        "label": "Request Close Order",
        "target": "ApprovalRequest",
        "description": "为高价值订单创建关闭审批单（ApprovalRequest），等待 Approver 审批",
        "parameters": {
            "order_id": {"type": "string", "required": True, "description": "目标 Order 主键"},
            "reason": {"type": "string", "required": True, "description": "关闭原因"},
        },
        "guardrails": ["订单存在且未关闭", "负责人不能为空", "同一订单不可重复提交待审批申请"],
    },
    "approve_request": {
        "label": "Approve Request",
        "target": "ApprovalRequest",
        "description": "批准待审批申请并执行对应写回；要求审批人角色且不能审批本人提交的申请",
        "parameters": {
            "approval_id": {"type": "string", "required": True, "description": "ApprovalRequest 主键"},
            "decision_comment": {"type": "string", "required": False, "description": "审批意见"},
        },
        "guardrails": ["仅 approver / ontology_admin", "职责分离：不能审批自己的申请", "申请必须 pending", "执行时二次校验订单状态"],
    },
    "reject_request": {
        "label": "Reject Request",
        "target": "ApprovalRequest",
        "description": "驳回待审批申请，不修改目标订单",
        "parameters": {
            "approval_id": {"type": "string", "required": True, "description": "ApprovalRequest 主键"},
            "decision_comment": {"type": "string", "required": False, "description": "驳回原因"},
        },
        "guardrails": ["仅 approver / ontology_admin", "不能审批自己的申请", "申请必须 pending"],
    },
    "propose_property": {
        "label": "Propose Ontology Property",
        "target": "OntologySchema",
        "description": "在本体开发分支上提议为某个 Object Type 新增属性，需 Ontology Admin 审批合并",
        "parameters": {
            "object_type": {"type": "string", "required": True},
            "property_name": {"type": "string", "required": True},
            "label": {"type": "string", "required": True},
            "property_type": {"type": "string", "required": True},
            "description": {"type": "string", "required": False},
        },
        "guardrails": ["对象类型必须存在", "属性名须为合法标识符且未存在"],
    },
    "review_schema_proposal": {
        "label": "Review Schema Proposal",
        "target": "OntologySchema",
        "description": "审批本体模型变更提案；通过后合并到生产本体并物化新属性",
        "parameters": {
            "proposal_id": {"type": "string", "required": True},
            "decision": {"type": "string", "required": True, "description": "approve 或 reject"},
            "decision_comment": {"type": "string", "required": False},
        },
        "guardrails": ["仅 ontology_admin", "不能审批本人提案", "提案必须 pending"],
    },
}

TEAM_MEMBERS = []


class ActionError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def get_conn(db_path=DB_PATH):
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


ONTOLOGY_LOGS = []


def _olog(message):
    ONTOLOGY_LOGS.append(f"[{datetime.now().strftime('%H:%M:%S')}] {message}")
    print(f"  [Ontology] {message}")


def load_schema_overlay():
    if not os.path.exists(SCHEMA_OVERLAY_PATH):
        return {"version": 1, "added_properties": [], "proposals": []}
    try:
        with open(SCHEMA_OVERLAY_PATH, encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("version", 1)
        data.setdefault("added_properties", [])
        data.setdefault("proposals", [])
        return data
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "added_properties": [], "proposals": []}


def save_schema_overlay(data):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with open(SCHEMA_OVERLAY_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _effective_object_types():
    """基础模型 + 已审批合并的 Schema 扩展属性。"""
    import copy

    types = copy.deepcopy(OBJECT_TYPES)
    overlay = load_schema_overlay()
    for item in overlay["added_properties"]:
        ot = item["object_type"]
        if ot in types and all(p["name"] != item["name"] for p in types[ot]["properties"]):
            types[ot]["properties"].append({
                "name": item["name"],
                "label": item["label"],
                "type": item["type"],
                "description": item.get("description", ""),
                "added_via_proposal": item["proposal_id"],
            })
    return types


def _ensure_audit_columns(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS action_audit_log (
            audit_id TEXT PRIMARY KEY,
            timestamp TEXT NOT NULL,
            actor TEXT NOT NULL,
            role TEXT NOT NULL,
            action_type TEXT NOT NULL,
            object_type TEXT NOT NULL,
            object_id TEXT NOT NULL,
            params TEXT,
            outcome TEXT NOT NULL,
            message TEXT NOT NULL
        )
    """)
    existing = {r["name"] for r in conn.execute("PRAGMA table_info(action_audit_log)").fetchall()}
    for col in ("approval_id TEXT", "before_value TEXT", "after_value TEXT"):
        name = col.split()[0]
        if name not in existing:
            conn.execute(f"ALTER TABLE action_audit_log ADD COLUMN {col}")


def index_ontology(db_path=DB_PATH):
    """将管道数据集物化为本体对象表，并应用派生属性与已合并的 Schema 扩展。"""
    print("\n=== Part 2: 本体建模 (Ontology Manager) ===")
    effective_types = _effective_object_types()
    overlay = load_schema_overlay()

    with get_conn(db_path) as conn:
        emp_map = {
            r["name"]: r["employee_id"]
            for r in conn.execute("SELECT employee_id, name FROM dataset_employees").fetchall()
        }
        conn.execute("DROP TABLE IF EXISTS obj_order")
        conn.execute("""
            CREATE TABLE obj_order AS
            SELECT order_id, item_name, consolidated_customer_id, customer_name,
                   status, assignee, days_until_due, order_due_date,
                   quantity, unit_price, source_system, facility_id,
                   ROUND(COALESCE(quantity, 0) * COALESCE(unit_price, 0), 2) AS total_amount,
                   CASE
                     WHEN status = 'closed' THEN 'none'
                     WHEN days_until_due < 0 THEN 'overdue'
                     WHEN days_until_due <= 7 THEN 'high'
                     WHEN days_until_due <= 30 THEN 'medium'
                     ELSE 'low'
                   END AS risk_level
            FROM dataset_all_orders
        """)
        conn.execute("ALTER TABLE obj_order ADD COLUMN assignee_employee_id TEXT")
        for name, emp_id in emp_map.items():
            conn.execute("UPDATE obj_order SET assignee_employee_id = ? WHERE assignee = ?", (emp_id, name))

        extra_order_props = [p for p in effective_types["Order"]["properties"] if p.get("added_via_proposal")]
        for p in extra_order_props:
            conn.execute(f"ALTER TABLE obj_order ADD COLUMN {p['name']} TEXT")

        conn.execute("CREATE INDEX idx_order_status ON obj_order(status)")
        conn.execute("CREATE INDEX idx_order_days ON obj_order(days_until_due)")
        conn.execute("CREATE INDEX idx_order_cust ON obj_order(consolidated_customer_id)")
        conn.execute("CREATE INDEX idx_order_emp ON obj_order(assignee_employee_id)")
        conn.execute("CREATE INDEX idx_order_fac ON obj_order(facility_id)")

        conn.execute("DROP TABLE IF EXISTS obj_customer")
        conn.execute("CREATE TABLE obj_customer AS SELECT * FROM dataset_customers")
        conn.execute("DROP TABLE IF EXISTS obj_employee")
        conn.execute("CREATE TABLE obj_employee AS SELECT * FROM dataset_employees")
        conn.execute("DROP TABLE IF EXISTS obj_facility")
        conn.execute("CREATE TABLE obj_facility AS SELECT * FROM dataset_facilities")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS obj_approval_request (
                approval_id TEXT PRIMARY KEY,
                title TEXT,
                action_type TEXT,
                target_order_id TEXT,
                payload TEXT,
                reason TEXT,
                status TEXT,
                requester TEXT,
                requester_role TEXT,
                approver TEXT,
                decision_comment TEXT,
                created_at TEXT,
                decided_at TEXT
            )
        """)
        _ensure_audit_columns(conn)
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

        counts = {
            ot: conn.execute(f"SELECT COUNT(*) FROM {meta['object_table']}").fetchone()[0]
            for ot, meta in effective_types.items()
        }

    TEAM_MEMBERS.clear()
    with get_conn(db_path) as conn:
        for r in conn.execute("SELECT employee_id, name, active FROM obj_employee ORDER BY employee_id").fetchall():
            TEAM_MEMBERS.append({"employee_id": r["employee_id"], "name": r["name"], "active": bool(r["active"])})

    _olog(f"本体版本 v{overlay['version']} 索引完成：{counts}")
    _olog("派生属性就绪：Order.total_amount, Order.risk_level；Order.assignee_employee_id 已解析")
    _olog("4 类 Link Types 就绪：CustomerOrders / EmployeeAssignedOrders / FacilityOrders / OrderApprovalRequests")
    return get_ontology_status(db_path)


def get_ontology_status(db_path=DB_PATH):
    effective_types = _effective_object_types()
    with get_conn(db_path) as conn:
        def count(table):
            row = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] if row else None

        ds_orders = count("dataset_all_orders")
        obj_orders = count("obj_order")
        pending_approvals = 0
        if count("obj_approval_request") is not None:
            pending_approvals = conn.execute("SELECT COUNT(*) FROM obj_approval_request WHERE status = 'pending'").fetchone()[0]

    return {
        "version": load_schema_overlay()["version"],
        "dataset_orders": ds_orders,
        "object_orders": obj_orders,
        "object_counts": {ot: count(meta["object_table"]) for ot, meta in effective_types.items()},
        "pending_approvals": pending_approvals,
        "audit_count": count("action_audit_log") or 0,
        "in_sync": ds_orders is not None and ds_orders == obj_orders,
        "logs": ONTOLOGY_LOGS[-20:],
    }


def reset_objects(db_path=DB_PATH):
    """恢复对象实例、审批单、Schema 扩展与审计日志到初始状态。"""
    if os.path.exists(SCHEMA_OVERLAY_PATH):
        os.remove(SCHEMA_OVERLAY_PATH)
    index_ontology(db_path)
    with get_conn(db_path) as conn:
        conn.execute("DELETE FROM obj_approval_request")
        conn.execute("DELETE FROM action_audit_log")
        exists = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='agent_tool_log'").fetchone()
        if exists:
            conn.execute("DELETE FROM agent_tool_log")


def _build_where(filters):
    clauses, params = [], []
    filters = filters or {}
    if filters.get("statuses"):
        clauses.append(f"status IN ({','.join('?' for _ in filters['statuses'])})")
        params.extend(filters["statuses"])
    if filters.get("items"):
        clauses.append(f"item_name IN ({','.join('?' for _ in filters['items'])})")
        params.extend(filters["items"])
    if filters.get("assignee"):
        clauses.append("assignee = ?")
        params.append(filters["assignee"])
    if filters.get("facility_id"):
        clauses.append("facility_id = ?")
        params.append(filters["facility_id"])
    if filters.get("unassigned_only"):
        clauses.append("(assignee IS NULL OR assignee = '')")
    if filters.get("max_days") is not None:
        clauses.append("days_until_due <= ?")
        params.append(int(filters["max_days"]))
    if filters.get("min_amount") is not None:
        clauses.append("total_amount >= ?")
        params.append(float(filters["min_amount"]))
    if filters.get("high_value_only"):
        clauses.append("total_amount >= ? AND status != 'closed'")
        params.append(HIGH_VALUE_THRESHOLD)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def query_object_set(filters=None, sort_by="days_until_due", sort_dir="asc", limit=100, offset=0, db_path=DB_PATH):
    where, params = _build_where(filters)
    allowed_sorts = {"days_until_due", "item_name", "customer_name", "status", "unit_price", "order_due_date", "total_amount", "risk_level"}
    sort_col = sort_by if sort_by in allowed_sorts else "days_until_due"
    direction = "DESC" if str(sort_dir).lower() == "desc" else "ASC"

    with get_conn(db_path) as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM obj_order{where}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM obj_order{where} ORDER BY {sort_col} {direction}, order_id ASC LIMIT ? OFFSET ?",
            params + [int(limit), int(offset)],
        ).fetchall()
        status_rows = conn.execute(f"SELECT status, COUNT(*) AS cnt FROM obj_order{where} GROUP BY status", params).fetchall()
        bucket_rows = conn.execute(
            f"""
            SELECT CASE
                WHEN days_until_due < 0 THEN 'overdue'
                WHEN days_until_due <= 7 THEN '0-7'
                WHEN days_until_due <= 30 THEN '8-30'
                WHEN days_until_due <= 60 THEN '31-60'
                ELSE '60+' END AS bucket, status, COUNT(*) AS cnt
            FROM obj_order{where} GROUP BY bucket, status
            """,
            params,
        ).fetchall()
        kpi = conn.execute(
            f"""
            SELECT COUNT(*) AS total,
              SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) AS open_cnt,
              SUM(CASE WHEN status = 'assigned' THEN 1 ELSE 0 END) AS assigned_cnt,
              SUM(CASE WHEN status = 'closed' THEN 1 ELSE 0 END) AS closed_cnt,
              SUM(CASE WHEN status != 'closed' AND days_until_due <= 7 THEN 1 ELSE 0 END) AS at_risk_cnt,
              SUM(CASE WHEN assignee IS NULL OR assignee = '' THEN 1 ELSE 0 END) AS unassigned_cnt,
              SUM(CASE WHEN status != 'closed' AND total_amount >= {HIGH_VALUE_THRESHOLD} THEN 1 ELSE 0 END) AS high_value_cnt
            FROM obj_order{where}
            """,
            params,
        ).fetchone()

    buckets_order = ["overdue", "0-7", "8-30", "31-60", "60+"]
    bucket_map = {b: {"open": 0, "assigned": 0, "closed": 0, "total": 0} for b in buckets_order}
    for r in bucket_rows:
        bucket_map[r["bucket"]][r["status"]] = r["cnt"]
        bucket_map[r["bucket"]]["total"] += r["cnt"]

    return {
        "total": total,
        "rows": [dict(r) for r in rows],
        "kpis": dict(kpi) if kpi else {},
        "status_counts": {r["status"]: r["cnt"] for r in status_rows},
        "due_buckets": [{"bucket": b, **bucket_map[b]} for b in buckets_order],
    }


def get_filter_options(db_path=DB_PATH):
    with get_conn(db_path) as conn:
        items = [r[0] for r in conn.execute("SELECT DISTINCT item_name FROM obj_order ORDER BY item_name")]
        assignees = [r[0] for r in conn.execute("SELECT DISTINCT assignee FROM obj_order WHERE assignee IS NOT NULL AND assignee != '' ORDER BY assignee")]
        facilities = [dict(r) for r in conn.execute("SELECT * FROM obj_facility ORDER BY facility_id")]
        team = []
        for r in conn.execute("SELECT employee_id, name, active FROM obj_employee ORDER BY employee_id"):
            cnt = conn.execute("SELECT COUNT(*) FROM obj_order WHERE assignee_employee_id = ? AND status != 'closed'", (r["employee_id"],)).fetchone()[0]
            team.append({"employee_id": r["employee_id"], "name": r["name"], "active": bool(r["active"]), "active_orders": cnt})
    return {"items": items, "assignees": assignees, "facilities": facilities, "team": team}


def _object_type_meta(object_type):
    meta = _effective_object_types().get(object_type)
    if not meta:
        raise ActionError("UNKNOWN_OBJECT_TYPE", f"未定义的对象类型: {object_type}")
    return meta


def _property_names(object_type):
    return {p["name"] for p in _object_type_meta(object_type)["properties"]}


def get_object(object_type, object_id, db_path=DB_PATH):
    meta = _object_type_meta(object_type)
    if not object_id or not isinstance(object_id, str):
        raise ActionError("INVALID_ARGUMENT", "object_id 必须是非空字符串")
    with get_conn(db_path) as conn:
        row = conn.execute(f"SELECT * FROM {meta['object_table']} WHERE {meta['primary_key']} = ?", (object_id,)).fetchone()
    return dict(row) if row else None


def _compile_object_filters(object_type, filters):
    valid_props = _property_names(object_type)
    clauses, params = [], []
    for item in filters or []:
        if not isinstance(item, dict):
            raise ActionError("INVALID_FILTER", "每个过滤条件必须是对象")
        prop = item.get("property")
        op = item.get("op", "eq")
        value = item.get("value")
        if prop not in valid_props:
            raise ActionError("INVALID_FILTER", f"对象 {object_type} 不存在属性: {prop}")
        if op in ("eq", "ne", "lt", "lte", "gt", "gte"):
            symbol = {"eq": "=", "ne": "!=", "lt": "<", "lte": "<=", "gt": ">", "gte": ">="}[op]
            clauses.append(f"{prop} {symbol} ?")
            params.append(value)
        elif op == "contains":
            clauses.append(f"CAST({prop} AS TEXT) LIKE ?")
            params.append(f"%{value}%")
        elif op == "in":
            if not isinstance(value, list) or not value or len(value) > 50:
                raise ActionError("INVALID_FILTER", "in 操作的 value 必须是 1~50 个元素的数组")
            clauses.append(f"{prop} IN ({','.join('?' for _ in value)})")
            params.extend(value)
        elif op == "is_null":
            clauses.append(f"({prop} IS NULL OR CAST({prop} AS TEXT) = '')")
        elif op == "not_null":
            clauses.append(f"({prop} IS NOT NULL AND CAST({prop} AS TEXT) != '')")
        else:
            raise ActionError("INVALID_FILTER", f"不支持的过滤操作: {op}")
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def query_objects(object_type, filters=None, sort_by=None, sort_dir="asc", limit=50, offset=0, saved_set=None, db_path=DB_PATH):
    if saved_set:
        spec = SAVED_OBJECT_SETS.get(saved_set)
        if not spec:
            raise ActionError("UNKNOWN_SAVED_SET", f"未命名的 Object Set: {saved_set}")
        if spec["object_type"] != object_type:
            raise ActionError("INVALID_ARGUMENT", f"Saved Set {saved_set} 属于 {spec['object_type']}，不是 {object_type}")
        filters = (filters or []) + spec["filters"]
    meta = _object_type_meta(object_type)
    valid_props = _property_names(object_type)
    where, params = _compile_object_filters(object_type, filters)
    sort_col = sort_by if sort_by in valid_props else meta["primary_key"]
    direction = "DESC" if str(sort_dir).lower() == "desc" else "ASC"
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))

    with get_conn(db_path) as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM {meta['object_table']}{where}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM {meta['object_table']}{where} ORDER BY {sort_col} {direction} LIMIT ? OFFSET ?",
            params + [limit, offset],
        ).fetchall()
    return {"object_type": object_type, "total": total, "rows": [dict(r) for r in rows], "limit": limit, "offset": offset, "saved_set": saved_set}


def traverse_link(link_name, object_type, object_id, db_path=DB_PATH):
    link = next((l for l in LINK_TYPES if l["name"] == link_name), None)
    if not link:
        raise ActionError("UNKNOWN_LINK", f"未定义的关系类型: {link_name}")
    if object_type not in (link["source"], link["target"]):
        raise ActionError("INVALID_LINK_DIRECTION", f"{object_type} 不能参与关系 {link_name}")

    from_obj = get_object(object_type, object_id, db_path)
    if not from_obj:
        raise ActionError("NOT_FOUND", f"{object_type} 对象不存在: {object_id}")

    if object_type == link["source"]:
        join_value = from_obj[link["source_key"]]
        target_meta = _object_type_meta(link["target"])
        sql = f"SELECT * FROM {target_meta['object_table']} WHERE {link['target_key']} = ? ORDER BY {target_meta['primary_key']}"
        direction = f"{link['source']} -> {link['target']}"
    else:
        join_value = from_obj[link["target_key"]]
        source_meta = _object_type_meta(link["source"])
        sql = f"SELECT * FROM {source_meta['object_table']} WHERE {link['source_key']} = ? ORDER BY {source_meta['primary_key']}"
        direction = f"{link['target']} -> {link['source']}"

    if join_value is None:
        rows = []
    else:
        with get_conn(db_path) as conn:
            rows = [dict(r) for r in conn.execute(sql, (join_value,)).fetchall()]
    return {"link": link, "direction": direction, "from": from_obj, "objects": rows, "count": len(rows)}


def get_order_detail(order_id, db_path=DB_PATH):
    order = get_object("Order", order_id, db_path)
    if not order:
        return None
    customer_link = traverse_link("CustomerOrders", "Order", order_id, db_path)
    facility_link = traverse_link("FacilityOrders", "Order", order_id, db_path)
    approvals_link = traverse_link("OrderApprovalRequests", "Order", order_id, db_path)
    employee = get_object("Employee", order["assignee_employee_id"], db_path) if order.get("assignee_employee_id") else None
    with get_conn(db_path) as conn:
        sibling_cnt = conn.execute(
            "SELECT COUNT(*) FROM obj_order WHERE consolidated_customer_id = ? AND status != 'closed'",
            (order["consolidated_customer_id"],),
        ).fetchone()[0]
        audits = [dict(r) for r in conn.execute(
            "SELECT * FROM action_audit_log WHERE object_id = ? ORDER BY timestamp DESC LIMIT 10", (order_id,)
        ).fetchall()]
    return {
        "order": order,
        "customer": customer_link["objects"][0] if customer_link["objects"] else None,
        "customer_active_orders": sibling_cnt,
        "employee": employee,
        "facility": facility_link["objects"][0] if facility_link["objects"] else None,
        "approvals": approvals_link["objects"],
        "audits": audits,
    }


def _write_audit(conn, actor, role, action_type, object_type, object_id, params, outcome, message, approval_id=None, before=None, after=None):
    conn.execute(
        "INSERT INTO action_audit_log (audit_id, timestamp, actor, role, action_type, object_type, object_id, params, outcome, message, approval_id, before_value, after_value) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            str(uuid.uuid4()), utc_now(), actor, role, action_type, object_type, object_id, params, outcome, message,
            approval_id,
            json.dumps(before, ensure_ascii=False, default=str) if before is not None else None,
            json.dumps(after, ensure_ascii=False, default=str) if after is not None else None,
        ),
    )


def _require_member(conn, name):
    row = conn.execute("SELECT * FROM obj_employee WHERE name = ?", (name,)).fetchone()
    if not row or not row["active"]:
        raise ActionError("GUARDRAIL_REJECTED", f"业务校验拦截：[{name}] 不是有效的在职团队成员")
    return dict(row)


def _execute_close(conn, order, actor, role, approval_id=None):
    before = {"status": order["status"], "assignee": order["assignee"]}
    conn.execute("UPDATE obj_order SET status = 'closed', risk_level = 'none' WHERE order_id = ?", (order["order_id"],))
    after = {"status": "closed", "assignee": order["assignee"]}
    msg = f"订单已关闭 (status: {order['status']} -> closed)，金额: ${order['total_amount']:,.2f}，负责人: {order['assignee']}"
    if approval_id:
        msg += f"（依据审批单 {approval_id[:8]}）"
    _write_audit(conn, actor, role, "close_order", "Order", order["order_id"], None, "SUCCESS", msg, approval_id, before, after)


def _create_close_approval(conn, order, actor, role, reason):
    existing = conn.execute(
        "SELECT approval_id FROM obj_approval_request WHERE target_order_id = ? AND action_type = 'close_order' AND status = 'pending'",
        (order["order_id"],),
    ).fetchone()
    if existing:
        raise ActionError("GUARDRAIL_REJECTED", f"该订单已有待审批的关闭申请 ({existing['approval_id'][:8]})，请勿重复提交")
    approval_id = str(uuid.uuid4())
    title = f"关闭高价值订单 · {order['item_name']} (${order['total_amount']:,.2f})"
    conn.execute(
        "INSERT INTO obj_approval_request VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            approval_id, title, "close_order", order["order_id"],
            json.dumps({"order_id": order["order_id"], "total_amount": order["total_amount"]}, ensure_ascii=False),
            reason or "高价值订单履约完成，申请关闭", "pending", actor, role, None, None, utc_now(), None,
        ),
    )
    msg = f"已创建关闭审批单 {approval_id[:8]}（金额 ${order['total_amount']:,.2f}），等待 Approver 审批"
    _write_audit(conn, actor, role, "request_close_order", "ApprovalRequest", approval_id, json.dumps({"order_id": order["order_id"]}), "SUCCESS", msg, approval_id)
    return {"ok": True, "approval_id": approval_id, "status": "pending", "message": msg}


def invoke_action(
    action_type,
    order_id=None,
    actor="system",
    role="viewer",
    new_assignee=None,
    reason=None,
    approval_id=None,
    decision_comment=None,
    decision=None,
    object_type=None,
    property_name=None,
    label=None,
    property_type=None,
    description=None,
    proposal_id=None,
    db_path=DB_PATH,
):
    """统一 Action 入口：权限 -> 业务 Guardrails / 审批 -> 写回 -> 前后值审计。"""
    db_path = db_path or DB_PATH
    if action_type not in ACTIONS:
        raise ActionError("UNKNOWN_ACTION", f"未定义的 Action: {action_type}")
    if role not in ROLES:
        raise ActionError("UNKNOWN_ROLE", f"未知角色: {role}")

    params = {k: v for k, v in {
        "order_id": order_id, "new_assignee": new_assignee, "reason": reason,
        "approval_id": approval_id, "decision": decision, "object_type": object_type,
        "property_name": property_name,
    }.items() if v is not None}
    params_str = json.dumps(params, ensure_ascii=False) if params else None
    target_type = ACTIONS[action_type]["target"]

    with get_conn(db_path) as conn:
        try:
            if not ROLES[role]["can_invoke_actions"]:
                raise ActionError("PERMISSION_DENIED", f"权限不足：角色 [{ROLES[role]['label']}] 无权执行 {ACTIONS[action_type]['label']}")

            if action_type in ("approve_request", "reject_request", "review_schema_proposal"):
                if action_type == "review_schema_proposal":
                    if not ROLES[role]["can_review_schema"]:
                        raise ActionError("PERMISSION_DENIED", "仅本体管理员 (ontology_admin) 可审批模型变更提案")
                elif not ROLES[role]["can_approve"]:
                    raise ActionError("PERMISSION_DENIED", "权限不足：仅履约主管 (approver) 或本体管理员可审批业务申请")

            if action_type == "reassign_order":
                order = conn.execute("SELECT * FROM obj_order WHERE order_id = ?", (order_id,)).fetchone()
                if not order:
                    raise ActionError("NOT_FOUND", f"订单不存在: {order_id}")
                if order["status"] == "closed":
                    raise ActionError("GUARDRAIL_REJECTED", "业务校验拦截：已关闭 (closed) 的订单不允许重新转派")
                member = _require_member(conn, new_assignee)
                new_status = "assigned" if order["status"] == "open" else order["status"]
                before = {"assignee": order["assignee"], "assignee_employee_id": order["assignee_employee_id"], "status": order["status"]}
                conn.execute(
                    "UPDATE obj_order SET assignee = ?, assignee_employee_id = ?, status = ? WHERE order_id = ?",
                    (new_assignee, member["employee_id"], new_status, order_id),
                )
                after = {"assignee": new_assignee, "assignee_employee_id": member["employee_id"], "status": new_status}
                msg = f"已将订单从 [{order['assignee'] or '未分配'}] 转派给 [{new_assignee} ({member['employee_id']})]，状态: {order['status']} -> {new_status}"
                _write_audit(conn, actor, role, action_type, "Order", order_id, params_str, "SUCCESS", msg, before=before, after=after)

            elif action_type == "close_order":
                order = conn.execute("SELECT * FROM obj_order WHERE order_id = ?", (order_id,)).fetchone()
                if not order:
                    raise ActionError("NOT_FOUND", f"订单不存在: {order_id}")
                if order["status"] == "closed":
                    raise ActionError("GUARDRAIL_REJECTED", "业务校验拦截：该订单已经是 closed 状态，不能重复关闭")
                if not order["assignee"]:
                    raise ActionError("GUARDRAIL_REJECTED", "业务校验拦截：该订单尚无负责人，无人认领的订单不允许关闭！请先执行 Reassign Order")
                if (order["total_amount"] or 0) >= HIGH_VALUE_THRESHOLD:
                    raise ActionError("APPROVAL_REQUIRED", f"治理拦截：订单金额 ${order['total_amount']:,.2f} ≥ ${HIGH_VALUE_THRESHOLD:,.0f}，属于高价值订单，请先调用 request_close_order 提交审批，由 Approver 批准后关闭")
                _execute_close(conn, dict(order), actor, role)
                msg = f"低价值订单已直接关闭 (status: {order['status']} -> closed)"

            elif action_type == "request_close_order":
                order = conn.execute("SELECT * FROM obj_order WHERE order_id = ?", (order_id,)).fetchone()
                if not order:
                    raise ActionError("NOT_FOUND", f"订单不存在: {order_id}")
                if order["status"] == "closed":
                    raise ActionError("GUARDRAIL_REJECTED", "该订单已经是 closed 状态，无需提交关闭审批")
                if not order["assignee"]:
                    raise ActionError("GUARDRAIL_REJECTED", "该订单尚无负责人，请先转派后再申请关闭")
                res = _create_close_approval(conn, dict(order), actor, role, reason)
                conn.commit()
                return res

            elif action_type in ("approve_request", "reject_request"):
                req = conn.execute("SELECT * FROM obj_approval_request WHERE approval_id = ?", (approval_id,)).fetchone()
                if not req:
                    raise ActionError("NOT_FOUND", f"审批单不存在: {approval_id}")
                if req["status"] != "pending":
                    raise ActionError("GUARDRAIL_REJECTED", f"该审批单已处理 ({req['status']})，不可重复审批")
                if req["requester"] == actor:
                    raise ActionError("GUARDRAIL_REJECTED", "职责分离拦截 (SoD)：申请人不能审批自己提交的申请，请切换其他 Approver 账号")
                now = utc_now()
                if action_type == "reject_request":
                    conn.execute(
                        "UPDATE obj_approval_request SET status = 'rejected', approver = ?, decision_comment = ?, decided_at = ? WHERE approval_id = ?",
                        (actor, decision_comment or "驳回", now, approval_id),
                    )
                    msg = f"已驳回审批单 {approval_id[:8]}：{decision_comment or '无补充说明'}"
                    _write_audit(conn, actor, role, action_type, "ApprovalRequest", approval_id, params_str, "SUCCESS", msg, approval_id)
                else:
                    if req["action_type"] == "close_order":
                        order = conn.execute("SELECT * FROM obj_order WHERE order_id = ?", (req["target_order_id"],)).fetchone()
                        if not order:
                            raise ActionError("NOT_FOUND", "目标订单已不存在")
                        if order["status"] == "closed":
                            raise ActionError("GUARDRAIL_REJECTED", "批准时二次校验失败：目标订单已被关闭")
                        if not order["assignee"]:
                            raise ActionError("GUARDRAIL_REJECTED", "批准时二次校验失败：目标订单当前无负责人")
                        _execute_close(conn, dict(order), actor, role, approval_id=approval_id)
                    conn.execute(
                        "UPDATE obj_approval_request SET status = 'approved', approver = ?, decision_comment = ?, decided_at = ? WHERE approval_id = ?",
                        (actor, decision_comment or "同意", now, approval_id),
                    )
                    msg = f"已批准审批单 {approval_id[:8]} 并执行写回：{req['title']}"
                    _write_audit(conn, actor, role, action_type, "ApprovalRequest", approval_id, params_str, "SUCCESS", msg, approval_id)

            elif action_type == "propose_property":
                if object_type not in OBJECT_TYPES:
                    raise ActionError("UNKNOWN_OBJECT_TYPE", f"未定义的对象类型: {object_type}")
                if not property_name or not property_name.replace("_", "").isalnum() or not property_name[0].islower():
                    raise ActionError("INVALID_ARGUMENT", "属性名必须是以小写字母开头的合法标识符")
                if property_name in _property_names(object_type):
                    raise ActionError("GUARDRAIL_REJECTED", f"属性 {object_type}.{property_name} 已存在")
                overlay = load_schema_overlay()
                if any(p["status"] == "pending" and p["object_type"] == object_type and p["name"] == property_name for p in overlay["proposals"]):
                    raise ActionError("GUARDRAIL_REJECTED", "相同属性的变更提案已在审批中")
                proposal_id = str(uuid.uuid4())
                overlay["proposals"].append({
                    "proposal_id": proposal_id,
                    "object_type": object_type,
                    "name": property_name,
                    "label": label or property_name,
                    "type": property_type or "string",
                    "description": description or "",
                    "status": "pending",
                    "author": actor,
                    "reviewer": None,
                    "decision_comment": None,
                    "created_at": utc_now(),
                    "decided_at": None,
                })
                save_schema_overlay(overlay)
                msg = f"已提交本体模型变更提案 {proposal_id[:8]}：为 {object_type} 新增属性 {property_name}，等待本体管理员审批合并"
                _write_audit(conn, actor, role, action_type, "OntologySchema", proposal_id, params_str, "SUCCESS", msg)

            elif action_type == "review_schema_proposal":
                if decision not in ("approve", "reject"):
                    raise ActionError("INVALID_ARGUMENT", "decision 必须是 approve 或 reject")
                overlay = load_schema_overlay()
                prop = next((p for p in overlay["proposals"] if p["proposal_id"] == proposal_id), None)
                if not prop:
                    raise ActionError("NOT_FOUND", f"模型变更提案不存在: {proposal_id}")
                if prop["status"] != "pending":
                    raise ActionError("GUARDRAIL_REJECTED", "该提案已处理，不可重复审批")
                if prop["author"] == actor:
                    raise ActionError("GUARDRAIL_REJECTED", "职责分离拦截：提案作者不能审批自己的模型变更")
                prop["status"] = "approved" if decision == "approve" else "rejected"
                prop["reviewer"] = actor
                prop["decision_comment"] = decision_comment or ("同意合并" if decision == "approve" else "驳回")
                prop["decided_at"] = utc_now()
                if decision == "approve":
                    overlay["version"] += 1
                    overlay["added_properties"].append({
                        "object_type": prop["object_type"], "name": prop["name"], "label": prop["label"],
                        "type": prop["type"], "description": prop["description"], "proposal_id": proposal_id,
                    })
                    target_table = OBJECT_TYPES[prop["object_type"]]["object_table"]
                    conn.execute(f"ALTER TABLE {target_table} ADD COLUMN {prop['name']} TEXT")
                    msg = f"模型变更已合并：本体升级至 v{overlay['version']}，{prop['object_type']} 新增属性 {prop['name']}（已物化）"
                else:
                    msg = f"模型变更提案 {proposal_id[:8]} 已驳回"
                save_schema_overlay(overlay)
                _write_audit(conn, actor, role, action_type, "OntologySchema", proposal_id, params_str, "SUCCESS", msg)

            conn.commit()
            return {"ok": True, "message": msg, "proposal_id": proposal_id if action_type == "propose_property" else None}

        except ActionError as e:
            _write_audit(conn, actor, role, action_type, target_type, order_id or approval_id or proposal_id or "-", params_str, "REJECTED", e.message, approval_id)
            conn.commit()
            raise


def list_approval_requests(status=None, limit=100, db_path=DB_PATH):
    limit = max(1, min(int(limit), 200))
    with get_conn(db_path) as conn:
        if status:
            rows = conn.execute("SELECT * FROM obj_approval_request WHERE status = ? ORDER BY created_at DESC LIMIT ?", (status, limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM obj_approval_request ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def list_audit_logs(limit=50, object_id=None, db_path=DB_PATH):
    limit = max(1, min(int(limit), 200))
    with get_conn(db_path) as conn:
        if object_id:
            rows = conn.execute("SELECT * FROM action_audit_log WHERE object_id = ? ORDER BY timestamp DESC LIMIT ?", (object_id, limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM action_audit_log ORDER BY timestamp DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def ontology_metadata():
    overlay = load_schema_overlay()
    return {
        "version": overlay["version"],
        "high_value_threshold": HIGH_VALUE_THRESHOLD,
        "object_types": _effective_object_types(),
        "link_types": LINK_TYPES,
        "saved_object_sets": SAVED_OBJECT_SETS,
        "actions": ACTIONS,
        "roles": ROLES,
        "schema_proposals": overlay["proposals"],
    }


if __name__ == "__main__":
    from pipeline import run_pipeline

    if not os.path.exists(DB_PATH):
        run_pipeline()
    index_ontology()
    reset_objects()
    print("\n--- 测试高价值订单审批与职责分离 ---")
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM obj_order WHERE total_amount >= 3000 AND assignee IS NOT NULL AND status != 'closed' LIMIT 1").fetchone()
    oid = row["order_id"]
    try:
        invoke_action("close_order", oid, "manager-1", "fulfillment_manager")
    except ActionError as e:
        print(f"[{e.code}] {e.message}")
    req = invoke_action("request_close_order", oid, "manager-1", "fulfillment_manager", reason="客户已签收")
    try:
        invoke_action("approve_request", actor="manager-1", role="approver", approval_id=req["approval_id"])
    except ActionError as e:
        print(f"[{e.code}] {e.message}")
    print(invoke_action("approve_request", actor="approver-1", role="approver", approval_id=req["approval_id"], decision_comment="核验无误"))
    reset_objects()
