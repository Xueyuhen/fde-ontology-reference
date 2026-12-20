"""
应用服务层：Workshop API + AIP 模拟 + 外部 Agent 工具接入。
"""

import json
import mimetypes
import os
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agent import chat, get_agent_manifest, invoke_tool, list_tool_logs
from lineage import get_instance_lineage, get_lineage_graph
from ontology import (
    ActionError,
    get_filter_options,
    get_ontology_status,
    get_order_detail,
    index_ontology,
    invoke_action,
    list_approval_requests,
    list_audit_logs,
    ontology_metadata,
    query_object_set,
    reset_objects,
)
from pipeline import get_pipeline_status, run_pipeline

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")


def build_aip_insights():
    """模拟 AIP Agent：读取未关闭且高风险的订单，结合团队负载给出处置建议（不直接改库）。"""
    urgent = query_object_set(
        filters={"max_days": 7, "statuses": ["open", "assigned"]},
        sort_by="days_until_due",
        sort_dir="asc",
        limit=200,
    )
    unassigned_urgent = [r for r in urgent["rows"] if not r["assignee"]]
    options = get_filter_options()
    active_team = sorted(
        [m for m in options["team"] if m["active"]],
        key=lambda m: m["active_orders"],
    )

    proposals = []
    for idx, order in enumerate(unassigned_urgent[:20]):
        candidate = active_team[idx % len(active_team)]
        proposals.append({
            "order_id": order["order_id"],
            "item_name": order["item_name"],
            "customer_name": order["customer_name"],
            "days_until_due": order["days_until_due"],
            "order_due_date": order["order_due_date"],
            "suggested_assignee": candidate["name"],
            "assignee_current_load": candidate["active_orders"],
            "reason": f"距到期仅 {order['days_until_due']} 天且无人认领；建议分配给当前在手订单较少的 {candidate['name']}",
        })

    summary = (
        f"在当前筛选范围内，共有 {urgent['total']} 笔 7 天内到期的未关闭订单，"
        f"其中 {len(unassigned_urgent)} 笔处于 open 状态且无人认领，存在履约超时风险。"
        f"以下为按团队负载均衡生成的转派建议（执行时将走 Ontology Action 权限与审计）："
    )
    return {
        "summary": summary,
        "urgent_total": urgent["total"],
        "unassigned_urgent": len(unassigned_urgent),
        "team_workload": options["team"],
        "proposals": proposals,
    }


def execute_aip_auto_assign():
    """AIP Agent 调用同一套 Ontology Action 执行转派，actor 标记为 aip-agent，受同样规则约束。"""
    insights = build_aip_insights()
    results = []
    for p in insights["proposals"]:
        try:
            res = invoke_action(
                action_type="reassign_order",
                order_id=p["order_id"],
                actor="aip-agent",
                role="fulfillment_manager",
                new_assignee=p["suggested_assignee"],
            )
            results.append({"order_id": p["order_id"], "ok": True, "message": res["message"]})
        except ActionError as e:
            results.append({"order_id": p["order_id"], "ok": False, "message": e.message})
    return {
        "executed": len(results),
        "succeeded": sum(1 for r in results if r["ok"]),
        "details": results,
    }


DISCONNECT_ERRORS = (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)


class DemoHandler(BaseHTTPRequestHandler):
    server_version = "FoundryOntologyDemo/1.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if "/api/" in (args[0] if args else ""):
            super().log_message(fmt, *args)

    def _send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except DISCONNECT_ERRORS:
            pass

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0))
        if length == 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def _serve_static(self, path):
        if path in ("/", ""):
            file_path = os.path.join(STATIC_DIR, "index.html")
        else:
            rel = path.lstrip("/")
            if rel.startswith("static/"):
                rel = rel[len("static/"):]
            file_path = os.path.normpath(os.path.join(STATIC_DIR, rel))
            if not file_path.startswith(STATIC_DIR):
                self.send_error(403)
                return

        if not os.path.isfile(file_path):
            self.send_error(404)
            return

        mime, _ = mimetypes.guess_type(file_path)
        if file_path.endswith(".js"):
            mime = "application/javascript"
        elif file_path.endswith(".css"):
            mime = "text/css"
        elif file_path.endswith(".html"):
            mime = "text/html"

        with open(file_path, "rb") as f:
            content = f.read()
        try:
            self.send_response(200)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(content)
        except DISCONNECT_ERRORS:
            pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/metadata":
                self._send_json({**ontology_metadata(), "filter_options": get_filter_options()})
            elif path == "/api/pipeline/status":
                self._send_json(get_pipeline_status())
            elif path == "/api/ontology/status":
                self._send_json(get_ontology_status())
            elif path == "/api/audit":
                self._send_json({"logs": list_audit_logs()})
            elif path == "/api/approvals":
                qs = urllib.parse.parse_qs(parsed.query)
                self._send_json({"requests": list_approval_requests(status=(qs.get("status") or [None])[0])})
            elif path == "/api/lineage":
                self._send_json(get_lineage_graph())
            elif path.startswith("/api/lineage/instance/"):
                parts = path[len("/api/lineage/instance/"):].split("/", 1)
                if len(parts) == 2:
                    inst = get_instance_lineage(urllib.parse.unquote(parts[0]), urllib.parse.unquote(parts[1]))
                    self._send_json(inst if inst else {"error": "Not found"}, status=200 if inst else 404)
                else:
                    self._send_json({"error": "Invalid path"}, status=400)
            elif path == "/api/agent/manifest":
                self._send_json(get_agent_manifest())
            elif path == "/api/agent/tool-logs":
                self._send_json({"logs": list_tool_logs()})
            elif path == "/api/aip/insights":
                self._send_json(build_aip_insights())
            elif path.startswith("/api/objects/Order/"):
                order_id = urllib.parse.unquote(path[len("/api/objects/Order/"):])
                detail = get_order_detail(order_id)
                if detail:
                    self._send_json(detail)
                else:
                    self._send_json({"error": "Order not found"}, status=404)
            elif path.startswith("/api/"):
                self._send_json({"error": "Not found"}, status=404)
            else:
                self._serve_static(path)
        except DISCONNECT_ERRORS:
            pass
        except Exception as e:
            self._send_json({"error": str(e)}, status=500)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            body = self._read_json()
            if path == "/api/objectset/query":
                result = query_object_set(
                    filters=body.get("filters"),
                    sort_by=body.get("sort_by", "days_until_due"),
                    sort_dir=body.get("sort_dir", "asc"),
                    limit=body.get("limit", 100),
                    offset=body.get("offset", 0),
                )
                self._send_json(result)
            elif path == "/api/actions/invoke":
                allowed_keys = (
                    "action_type", "order_id", "new_assignee", "reason", "approval_id",
                    "decision_comment", "decision", "object_type", "property_name",
                    "label", "property_type", "description", "proposal_id",
                )
                result = invoke_action(
                    **{k: body.get(k) for k in allowed_keys},
                    actor=body.get("actor", "manager-1"),
                    role=body.get("role", "fulfillment_manager"),
                )
                self._send_json(result)
            elif path == "/api/aip/auto-assign":
                self._send_json(execute_aip_auto_assign())
            elif path == "/api/reset":
                reset_objects()
                self._send_json({"ok": True, "message": "本体对象与审计日志已重置为管道初始状态"})
            elif path == "/api/pipeline/run":
                rows = run_pipeline()
                self._send_json({"ok": True, "rows": rows, "message": f"管道执行完成，all_orders 已物化 {rows} 行。请前往 Part 2 重新索引本体以同步对象。"})
            elif path == "/api/ontology/reindex":
                status = index_ontology()
                self._send_json({"ok": True, "status": status, "message": f"本体 v{status['version']} 索引完成：{status['object_counts']}"})
            elif path == "/api/agent/tools/invoke":
                result = invoke_tool(
                    body.get("tool"),
                    body.get("arguments"),
                    actor=body.get("actor", "external-agent"),
                    role=body.get("role", "fulfillment_manager"),
                )
                self._send_json({"ok": True, "tool": body.get("tool"), "result": result})
            elif path == "/api/agent/chat":
                result = chat(
                    body.get("message"),
                    role=body.get("role", "fulfillment_manager"),
                    actor=body.get("actor", "local-agent"),
                    context=body.get("context"),
                )
                self._send_json(result)
            else:
                self._send_json({"error": "Not found"}, status=404)
        except DISCONNECT_ERRORS:
            pass
        except ActionError as e:
            self._send_json({"ok": False, "code": e.code, "error": e.message}, status=400)
        except Exception as e:
            self._send_json({"error": str(e)}, status=500)


class DemoHTTPServer(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = True


def start_server(port=8000):
    httpd = DemoHTTPServer(("127.0.0.1", port), DemoHandler)
    print(f"\n=== Part 3 & AIP: 应用服务已启动 ===")
    print(f"  请在浏览器打开: http://127.0.0.1:{port}")
    print("  按 Ctrl+C 停止服务\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        httpd.server_close()
