"""
血缘服务 (Lineage)：覆盖数据集血缘、字段级血缘与对象实例级血缘。
所有节点与映射均从 pipeline.py 的转换定义和 ontology.py 的本体元数据动态生成。
"""

from ontology import ACTIONS, LINK_TYPES, get_conn, get_object, ontology_metadata
from pipeline import DB_PATH, PIPELINE_TRANSFORMATIONS


def get_lineage_graph():
    meta = ontology_metadata()
    object_types = meta["object_types"]
    nodes = {}
    edges = []

    def add_node(node_id, node_type, label, description="", layer=0, extra=None):
        nodes[node_id] = {
            "id": node_id, "type": node_type, "label": label,
            "description": description, "layer": layer, **(extra or {}),
        }

    def add_edge(src, dst, label=""):
        edges.append({"source": src, "target": dst, "label": label})

    raw_files = [
        ("orders_office_goods.csv", "公司 A 订单 CSV", "orderId / dueDateTime / customer_id (A...)"),
        ("orders_bureau_transactional_system.csv", "公司 B 订单 CSV", "order_id / order_due_date / customer_id (UUID)"),
        ("consolidated_customers.csv", "统一客户主表", "officegoods_customer_id ↔ bureau_customer_id"),
        ("employees.csv", "员工主数据", "employee_id / name / active / home_facility_id"),
        ("facilities.csv", "履约中心主数据", "facility_id / region / daily_capacity"),
    ]
    for fname, label, desc in raw_files:
        add_node(f"src:{fname}", "source", label, desc, layer=0, extra={"file": fname})

    for t in PIPELINE_TRANSFORMATIONS:
        add_node(f"tf:{t['id']}", "transform", t["label"], "；".join(t["rules"]), layer=1, extra={"rules": t["rules"]})
        for inp in t["inputs"]:
            src_id = f"src:{inp}" if inp.endswith(".csv") else f"ds:{inp}"
            if src_id in nodes or inp in ("branch_a", "branch_b", "joined_orders"):
                if inp in ("branch_a", "branch_b", "joined_orders"):
                    add_node(f"ds:{inp}", "dataset", inp, "管道中间数据集", layer=1)
                add_edge(src_id, f"tf:{t['id']}", "input")
        out_id = f"ds:{t['output']}"
        if t["output"] not in ("branch_a", "branch_b", "joined_orders"):
            add_edge(f"tf:{t['id']}", out_id, "output")

    dataset_labels = {
        "dataset_all_orders": ("all_orders (统一订单数据集)", "1,492 行，12 列，含 source_system / facility_id"),
        "dataset_customers": ("dataset_customers", "59 个统一客户"),
        "dataset_employees": ("dataset_employees", "14 名员工（13 在职 / 1 离职）"),
        "dataset_facilities": ("dataset_facilities", "2 个履约中心"),
    }
    for ds, (label, desc) in dataset_labels.items():
        add_node(f"ds:{ds}", "dataset", label, desc, layer=2)

    add_node("tf:index_ontology", "transform", "Ontology Indexing & Derivation", "物化对象、解析员工外键、计算派生属性、应用已审批 Schema 扩展", layer=3)
    for ot, ometa in object_types.items():
        add_node(f"ot:{ot}", "object_type", f"Object: {ot}", ometa["description"], layer=4, extra={
            "primary_key": ometa["primary_key"], "title_property": ometa["title_property"],
            "property_count": len(ometa["properties"]),
        })
        if ometa["backing_dataset"] == "ontology_native":
            add_edge("tf:index_ontology", f"ot:{ot}", "native")
        else:
            add_edge(f"ds:{ometa['backing_dataset']}", f"tf:index_ontology", "backing")
    add_edge("tf:index_ontology", "ot:Order", "index + derive")
    add_edge("ot:Employee", "ot:Order", "resolve assignee → employee_id")

    for ot in object_types:
        for consumer, label in (("app:workshop", "Workshop 仪表盘"), ("app:agent", "Agent / AIP Tools")):
            if consumer not in nodes:
                add_node(consumer, "consumer", label, "共享同一本体语义层", layer=5)
            add_edge(f"ot:{ot}", consumer, "query / traverse")

    for action_key, action in ACTIONS.items():
        aid = f"action:{action_key}"
        add_node(aid, "action", action["label"], action["description"], layer=5)
        if action["target"] in object_types:
            add_edge(f"ot:{action['target']}", aid, "governed by")
        if action_key in ("close_order", "approve_request"):
            add_edge(aid, "ot:Order", "writes + audit")

    field_lineage = {
        "Order.order_id": {"upstream": ["orders_office_goods.csv:orderId", "orders_bureau_transactional_system.csv:order_id"], "rule": "rename + trim + non-null filter"},
        "Order.customer_name": {"upstream": ["consolidated_customers.csv:customer_name"], "rule": "join on officegoods_customer_id / bureau_customer_id"},
        "Order.assignee_employee_id": {"upstream": ["orders_*.csv:assignee", "employees.csv:name", "employees.csv:employee_id"], "rule": "resolve Employee.name → employee_id at index time"},
        "Order.facility_id": {"upstream": ["orders_*.csv (source_system)"], "rule": "office_goods → FAC-EAST; bureau_txn → FAC-WEST"},
        "Order.total_amount": {"upstream": ["orders_*.csv:quantity", "orders_*.csv:unit_price"], "rule": "ROUND(quantity * unit_price, 2) [derived]"},
        "Order.risk_level": {"upstream": ["orders_*.csv:status", "orders_*.csv:days_until_due"], "rule": "closed→none; <0→overdue; ≤7→high; ≤30→medium; else low [derived]"},
    }

    return {
        "version": meta["version"],
        "nodes": list(nodes.values()),
        "edges": edges,
        "field_lineage": field_lineage,
        "stats": {
            "sources": sum(1 for n in nodes.values() if n["type"] == "source"),
            "datasets": sum(1 for n in nodes.values() if n["type"] == "dataset"),
            "object_types": len(object_types),
            "link_types": len(LINK_TYPES),
            "actions": len(ACTIONS),
        },
    }


def get_instance_lineage(object_type, object_id, db_path=DB_PATH):
    """单个业务对象的端到端血缘：来源文件 → 清洗/映射 → 关系解析 → Action/审批历史。"""
    obj = get_object(object_type, object_id, db_path)
    if obj is None:
        return None
    meta = ontology_metadata()["object_types"][object_type]
    steps = []

    if object_type == "Order":
        src_file = "orders_office_goods.csv" if obj["source_system"] == "office_goods" else "orders_bureau_transactional_system.csv"
        steps.append({"stage": "1. Source of Record", "detail": f"{src_file} · 原始客户键与订单键经标准化", "kind": "source"})
        steps.append({"stage": "2. Pipeline Clean & Join", "detail": f"列名/日期统一 → Join consolidated_customers ({obj['consolidated_customer_id'][:8]}…) → Union all_orders", "kind": "transform"})
        steps.append({"stage": "3. Facility Routing", "detail": f"source_system={obj['source_system']} → facility_id={obj['facility_id']}", "kind": "transform"})
        steps.append({"stage": "4. Ontology Derivation", "detail": f"total_amount = {obj['quantity']} × {obj['unit_price']} = ${obj['total_amount']:,.2f}；risk_level = {obj['risk_level']}；assignee_employee_id = {obj['assignee_employee_id'] or 'null'}", "kind": "ontology"})
    elif object_type == "ApprovalRequest":
        steps.append({"stage": "1. Ontology Native Object", "detail": f"由 Action request_close_order 创建，目标订单 {obj['target_order_id']}", "kind": "ontology"})
        steps.append({"stage": "2. Separation of Duties", "detail": f"申请人: {obj['requester']} ({obj['requester_role']}) → 审批人: {obj['approver'] or '待处理'}", "kind": "governance"})
    else:
        steps.append({"stage": "1. Master Data Source", "detail": f"backing dataset: {meta['backing_dataset']}", "kind": "source"})
        steps.append({"stage": "2. Ontology Index", "detail": f"主键 {meta['primary_key']}={object_id}", "kind": "ontology"})

    with get_conn(db_path) as conn:
        if object_type == "Order":
            approvals = [dict(r) for r in conn.execute(
                "SELECT * FROM obj_approval_request WHERE target_order_id = ? ORDER BY created_at ASC", (object_id,)
            ).fetchall()]
            related_ids = [object_id] + [a["approval_id"] for a in approvals]
            placeholders = ",".join("?" for _ in related_ids)
            audits = [dict(r) for r in conn.execute(
                f"SELECT * FROM action_audit_log WHERE object_id IN ({placeholders}) ORDER BY timestamp ASC",
                related_ids,
            ).fetchall()]
        else:
            approvals = []
            audits = [dict(r) for r in conn.execute(
                "SELECT * FROM action_audit_log WHERE object_id = ? ORDER BY timestamp ASC", (object_id,)
            ).fetchall()]

    return {
        "object_type": object_type,
        "object_id": object_id,
        "title": obj[meta["title_property"]],
        "steps": steps,
        "approvals": approvals,
        "audits": audits,
    }
