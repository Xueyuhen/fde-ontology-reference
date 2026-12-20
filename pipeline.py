"""
Part 1 · 数据管道 (对应 Palantir Foundry: Pipeline Builder)
职责：把两套异构订单系统 + 客户主表，清洗、关联、合并成统一的 all_orders 数据集。
原则：先各自清洗（Clean），再关联客户主表（Join），最后合并（Union），物化输出（Materialize）。
"""

import csv
import os
import sqlite3
import sys
from datetime import datetime

if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
DB_PATH = os.path.join(OUTPUT_DIR, "foundry_demo.db")
ALL_ORDERS_CSV = os.path.join(OUTPUT_DIR, "all_orders.csv")

UNIFIED_COLUMNS = [
    "order_id",
    "consolidated_customer_id",
    "customer_name",
    "status",
    "assignee",
    "quantity",
    "item_name",
    "unit_price",
    "order_due_date",
    "days_until_due",
    "source_system",
    "facility_id",
]

PIPELINE_TRANSFORMATIONS = [
    {
        "id": "clean_a",
        "label": "Clean A (Office Goods)",
        "inputs": ["orders_office_goods.csv"],
        "output": "branch_a",
        "rules": ["rename orderId → order_id", "rename dueDateTime → order_due_date", "cast M/D/YYYY → ISO date", "filter empty order_id", "derive facility_id = FAC-EAST"],
    },
    {
        "id": "clean_b",
        "label": "Clean B (Bureau Txn)",
        "inputs": ["orders_bureau_transactional_system.csv"],
        "output": "branch_b",
        "rules": ["normalize order_due_date → ISO date", "cast numeric columns", "filter empty order_id", "derive facility_id = FAC-WEST"],
    },
    {
        "id": "join_customers",
        "label": "Join Customer Crosswalk",
        "inputs": ["branch_a", "branch_b", "consolidated_customers.csv"],
        "output": "joined_orders",
        "rules": ["A: customer_id = officegoods_customer_id", "B: customer_id = bureau_customer_id", "map to consolidated_customer_id + customer_name"],
    },
    {
        "id": "union_orders",
        "label": "Union & Materialize",
        "inputs": ["joined_orders"],
        "output": "dataset_all_orders",
        "rules": ["union A + B on identical 12-column schema", "add source_system lineage tag", "materialize output/all_orders.csv"],
    },
]


PIPELINE_LOGS = []


def log(step, message):
    line = f"[{datetime.now().strftime('%H:%M:%S')}] [{step}] {message}"
    PIPELINE_LOGS.append(line)
    print(f"  [Pipeline · {step}] {message}")


def get_pipeline_status(db_path=DB_PATH):
    """返回原始数据源结构对比、样例行以及物化数据集状态，供 Part 1 视图展示。"""
    sources = []
    specs = [
        ("orders_office_goods.csv", "公司 A · Office Goods", "orderId / dueDateTime (M/D/YYYY)"),
        ("orders_bureau_transactional_system.csv", "公司 B · Bureau Txn", "order_id / order_due_date (M/D/YYYY)"),
        ("consolidated_customers.csv", "统一客户主表 (Crosswalk)", "officegoods_customer_id ↔ bureau_customer_id"),
        ("employees.csv", "员工主数据 (Employee Master)", "employee_id / active / home_facility_id"),
        ("facilities.csv", "履约中心主数据 (Facility Master)", "facility_id / region / daily_capacity"),
    ]
    for fname, label, note in specs:
        fpath = os.path.join(DATA_DIR, fname)
        if not os.path.exists(fpath):
            continue
        with open(fpath, encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            cols = reader.fieldnames or []
            sample = []
            count = 0
            for row in reader:
                count += 1
                if len(sample) < 3:
                    sample.append(dict(row))
        sources.append({"file": fname, "label": label, "note": note, "columns": cols, "rows": count, "sample": sample})

    dataset_rows = None
    if os.path.exists(db_path):
        with sqlite3.connect(db_path) as conn:
            exists = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='dataset_all_orders'").fetchone()
            if exists:
                dataset_rows = conn.execute("SELECT COUNT(*) FROM dataset_all_orders").fetchone()[0]

    preview = []
    if os.path.exists(ALL_ORDERS_CSV):
        with open(ALL_ORDERS_CSV, encoding="utf-8", newline="") as f:
            for i, row in enumerate(csv.DictReader(f)):
                if i >= 30:
                    break
                preview.append(row)

    return {
        "sources": sources,
        "unified_columns": UNIFIED_COLUMNS,
        "dataset_rows": dataset_rows,
        "preview": preview,
        "logs": PIPELINE_LOGS[-30:],
    }


def parse_date(raw):
    """把 M/D/YYYY 统一转换为 ISO YYYY-MM-DD（对应 Foundry 中的 Date -> Timestamp 类型转换）。"""
    raw = (raw or "").strip()
    if not raw:
        return None
    return datetime.strptime(raw, "%m/%d/%Y").strftime("%Y-%m-%d")


def clean_office_goods(path):
    """清洗公司 A（Office Goods）订单流：重命名驼峰列名、统一日期格式、剔除非空主键、转换数值类型。"""
    with open(path, encoding="utf-8-sig", newline="") as f:
        raw_rows = list(csv.DictReader(f))

    cleaned = []
    dropped = 0
    for r in raw_rows:
        order_id = (r.get("orderId") or "").strip()
        if not order_id:
            dropped += 1
            continue
        cleaned.append({
            "order_id": order_id,
            "_source_customer_id": (r.get("customer_id") or "").strip(),
            "status": (r.get("status") or "").strip().lower(),
            "assignee": (r.get("assignee") or "").strip() or None,
            "quantity": int(r["quantity"]) if (r.get("quantity") or "").strip() else None,
            "item_name": (r.get("item_name") or "").strip(),
            "unit_price": float(r["unit_price"]) if (r.get("unit_price") or "").strip() else None,
            "order_due_date": parse_date(r.get("dueDateTime")),
            "days_until_due": int(r["days_until_due"]) if (r.get("days_until_due") or "").strip() else None,
            "source_system": "office_goods",
        })
    log("Clean A", f"orders_office_goods: 读取 {len(raw_rows)} 行，剔除空主键 {dropped} 行，输出 {len(cleaned)} 行")
    return cleaned


def clean_bureau(path):
    """清洗公司 B（Bureau）订单流：统一列名规范、转换日期类型、剔除非空主键。"""
    with open(path, encoding="utf-8-sig", newline="") as f:
        raw_rows = list(csv.DictReader(f))

    cleaned = []
    dropped = 0
    for r in raw_rows:
        order_id = (r.get("order_id") or "").strip()
        if not order_id:
            dropped += 1
            continue
        cleaned.append({
            "order_id": order_id,
            "_source_customer_id": (r.get("customer_id") or "").strip(),
            "status": (r.get("status") or "").strip().lower(),
            "assignee": (r.get("assignee") or "").strip() or None,
            "quantity": int(r["quantity"]) if (r.get("quantity") or "").strip() else None,
            "item_name": (r.get("item_name") or "").strip(),
            "unit_price": float(r["unit_price"]) if (r.get("unit_price") or "").strip() else None,
            "order_due_date": parse_date(r.get("order_due_date")),
            "days_until_due": int(r["days_until_due"]) if (r.get("days_until_due") or "").strip() else None,
            "source_system": "bureau_txn",
        })
    log("Clean B", f"orders_bureau_txn: 读取 {len(raw_rows)} 行，剔除空主键 {dropped} 行，输出 {len(cleaned)} 行")
    return cleaned


def load_customer_master(path):
    """读取已对齐的客户主表（Crosswalk），建立两套客户 ID -> 统一客户 ID 的映射。"""
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    by_office = {r["officegoods_customer_id"].strip(): r for r in rows}
    by_bureau = {r["bureau_customer_id"].strip(): r for r in rows}
    log("Load Master", f"consolidated_customers: 加载 {len(rows)} 条统一客户主数据")
    return rows, by_office, by_bureau


def join_customers(orders, lookup, source_key):
    """将订单流与客户主表关联（Left Join），补齐 consolidated_customer_id 和 customer_name。"""
    joined = []
    unmatched = 0
    for o in orders:
        cust = lookup.get(o["_source_customer_id"])
        row = {k: o.get(k) for k in UNIFIED_COLUMNS}
        if cust:
            row["consolidated_customer_id"] = cust["consolidated_customer_id"].strip()
            row["customer_name"] = cust["customer_name"].strip()
        else:
            unmatched += 1
            row["consolidated_customer_id"] = None
            row["customer_name"] = "(未匹配客户)"
        row["facility_id"] = "FAC-EAST" if o["source_system"] == "office_goods" else "FAC-WEST"
        joined.append(row)
    log("Join", f"{source_key}: 关联客户主表成功 {len(joined) - unmatched} 行，未匹配 {unmatched} 行")
    return joined


def run_pipeline(db_path=DB_PATH):
    """执行完整 ETL 管道，物化 all_orders.csv 并写入 SQLite 的 dataset_all_orders 表。"""
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    print("\n=== Part 1: 数据管道 (Pipeline Builder) ===")

    customers, by_office, by_bureau = load_customer_master(os.path.join(DATA_DIR, "consolidated_customers.csv"))
    branch_a = clean_office_goods(os.path.join(DATA_DIR, "orders_office_goods.csv"))
    branch_b = clean_bureau(os.path.join(DATA_DIR, "orders_bureau_transactional_system.csv"))

    joined_a = join_customers(branch_a, by_office, "Office Goods")
    joined_b = join_customers(branch_b, by_bureau, "Bureau Txn")

    all_orders = joined_a + joined_b
    log("Union", f"合并两条分支 -> all_orders 共 {len(all_orders)} 行，{len(UNIFIED_COLUMNS)} 列")

    with open(ALL_ORDERS_CSV, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=UNIFIED_COLUMNS)
        writer.writeheader()
        writer.writerows(all_orders)
    log("Materialize", f"数据集已物化到 output/all_orders.csv")

    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE IF EXISTS dataset_all_orders")
        conn.execute("""
            CREATE TABLE dataset_all_orders (
                order_id TEXT PRIMARY KEY,
                consolidated_customer_id TEXT,
                customer_name TEXT,
                status TEXT,
                assignee TEXT,
                quantity INTEGER,
                item_name TEXT,
                unit_price REAL,
                order_due_date TEXT,
                days_until_due INTEGER,
                source_system TEXT,
                facility_id TEXT
            )
        """)
        placeholders = ",".join(["?"] * len(UNIFIED_COLUMNS))
        conn.executemany(
            f"INSERT INTO dataset_all_orders ({','.join(UNIFIED_COLUMNS)}) VALUES ({placeholders})",
            [tuple(r[c] for c in UNIFIED_COLUMNS) for r in all_orders],
        )
        conn.execute("DROP TABLE IF EXISTS dataset_customers")
        conn.execute("""
            CREATE TABLE dataset_customers (
                consolidated_customer_id TEXT PRIMARY KEY,
                customer_name TEXT,
                officegoods_customer_id TEXT,
                bureau_customer_id TEXT
            )
        """)
        conn.executemany(
            "INSERT INTO dataset_customers VALUES (?, ?, ?, ?)",
            [
                (
                    c["consolidated_customer_id"].strip(),
                    c["customer_name"].strip(),
                    c["officegoods_customer_id"].strip(),
                    c["bureau_customer_id"].strip(),
                )
                for c in customers
            ],
        )
        conn.execute("DROP TABLE IF EXISTS dataset_employees")
        conn.execute("""
            CREATE TABLE dataset_employees (
                employee_id TEXT PRIMARY KEY,
                name TEXT,
                role TEXT,
                active INTEGER,
                home_facility_id TEXT
            )
        """)
        with open(os.path.join(DATA_DIR, "employees.csv"), encoding="utf-8-sig", newline="") as f:
            emp_rows = list(csv.DictReader(f))
        conn.executemany(
            "INSERT INTO dataset_employees VALUES (?, ?, ?, ?, ?)",
            [
                (e["employee_id"].strip(), e["name"].strip(), e["role"].strip(), 1 if e["active"].strip().lower() == "true" else 0, e["home_facility_id"].strip())
                for e in emp_rows
            ],
        )
        conn.execute("DROP TABLE IF EXISTS dataset_facilities")
        conn.execute("""
            CREATE TABLE dataset_facilities (
                facility_id TEXT PRIMARY KEY,
                facility_name TEXT,
                region TEXT,
                daily_capacity INTEGER
            )
        """)
        with open(os.path.join(DATA_DIR, "facilities.csv"), encoding="utf-8-sig", newline="") as f:
            fac_rows = list(csv.DictReader(f))
        conn.executemany(
            "INSERT INTO dataset_facilities VALUES (?, ?, ?, ?)",
            [(x["facility_id"].strip(), x["facility_name"].strip(), x["region"].strip(), int(x["daily_capacity"])) for x in fac_rows],
        )
        log("Master Data", f"加载员工 {len(emp_rows)} 条、履约中心 {len(fac_rows)} 条 -> dataset_employees / dataset_facilities")
    log("Deploy", f"管道部署完成，数据集已写入 SQLite ({os.path.relpath(db_path, BASE_DIR)})")
    return len(all_orders)


if __name__ == "__main__":
    run_pipeline()
