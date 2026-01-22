#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sys
import os
from pathlib import Path

# add lib directory to path
LIB_DIR = Path(__file__).parent.parent.parent.parent.parent / "lib"
sys.path.insert(0, str(LIB_DIR))

# import common library
from workflow_logger import setup_encoding, log_info, log_success, log_error, log_progress

setup_encoding()

def main(inputs_json):
    print("=" * 60)
    log_info("start")
    print("=" * 60)
        
    try:
        log_progress("executing process(dummy)")
        log_success("OK")

    except Exception as e:
        log_error(f"Error occurs: {e}")
        import traceback
        traceback.print_exc()
        return 1

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("[ERROR] No input data")
        sys.exit(1)
    sys.exit(main(sys.argv[1]))
