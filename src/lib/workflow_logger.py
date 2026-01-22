#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ワークフロー共通ログ処理モジュール

各ワークフローで使用する共通のログ出力関数とUTF-8エンコーディング設定を提供します。
"""

import sys


def setup_encoding():
    """
    標準出力をUTF-8に設定する（文字化け対策）
    
    Windows環境やリダイレクト時にUTF-8以外のエンコーディングが
    使用される場合に備え、明示的にUTF-8を設定します。
    """
    if sys.stdout.encoding != 'utf-8':
        import codecs
        sys.stdout = codecs.getwriter('utf-8')(sys.stdout.buffer, 'strict')
        sys.stderr = codecs.getwriter('utf-8')(sys.stderr.buffer, 'strict')


def log_info(message):
    """
    情報ログ出力
    
    Args:
        message: ログメッセージ
    """
    print(f"[INFO] {message}")
    sys.stdout.flush()


def log_success(message):
    """
    成功ログ出力
    
    Args:
        message: ログメッセージ
    """
    print(f"[SUCCESS] {message}")
    sys.stdout.flush()


def log_error(message):
    """
    エラーログ出力
    
    Args:
        message: ログメッセージ
    """
    print(f"[ERROR] {message}")
    sys.stdout.flush()


def log_progress(message):
    """
    進捗ログ出力
    
    Args:
        message: ログメッセージ
    """
    print(f"  → {message}")
    sys.stdout.flush()


def log_warning(message):
    """
    警告ログ出力
    
    Args:
        message: ログメッセージ
    """
    print(f"[WARNING] {message}")
    sys.stdout.flush()
