"""
Palantir Foundry 本体思想 · 本地可运行 Demo 一键启动入口
用法：
  python run.py              # 首次自动跑管道+建本体，然后启动 Web 服务
  python run.py --rebuild    # 强制重新执行数据管道与本体索引
  python run.py --port 8080  # 指定端口
"""

import argparse
import os
import sys

if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from ontology import DB_PATH, index_ontology
from pipeline import run_pipeline
from server import start_server


def main():
    parser = argparse.ArgumentParser(description="Palantir Ontology End-to-End Demo")
    parser.add_argument("--rebuild", action="store_true", help="重新运行数据管道并重建本体索引")
    parser.add_argument("--port", type=int, default=8000, help="Web 服务端口（默认 8000）")
    args = parser.parse_args()

    print("=" * 64)
    print(" Palantir Foundry 本体工程 Demo (本地零依赖版)")
    print("=" * 64)

    if args.rebuild or not os.path.exists(DB_PATH):
        run_pipeline()
        index_ontology()
    else:
        print(f"\n检测到已物化的本体库 ({os.path.relpath(DB_PATH)}), 跳过重建。如需重置请加 --rebuild")

    start_server(port=args.port)


if __name__ == "__main__":
    main()
