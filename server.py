#!/usr/bin/env python3
"""Attila 数据工作台入口：python workbench/server.py --port 8765"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

if __name__ == "__main__":
    from wb.http_server import main
    main()
