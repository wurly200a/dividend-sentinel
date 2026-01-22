#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sys
import os
import json
import glob
import re
import subprocess
from collections import OrderedDict
from io import StringIO
from pathlib import Path
from datetime import datetime
from typing import Optional

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QListWidget, QMessageBox, QMenu, QScrollArea,
    QTextEdit, QSplitter, QTabWidget, QLineEdit, QComboBox, QTabBar, QFileDialog,
    QListView, QStyledItemDelegate, QStyle, QTreeWidget, QTreeWidgetItem,
    QRadioButton, QButtonGroup
)
from PyQt5.QtCore import Qt, QPoint, QProcess, pyqtSignal, QObject, QTimer, QSettings, QCoreApplication
from PyQt5.QtGui import QTextCursor, QFont, QFontMetrics, QColor, QIcon, QTextDocument, QAbstractTextDocumentLayout


def _get_min_ui_font_point_size() -> int:
    """UIの最小フォントサイズ（pt）を返す。

    環境変数 `APP_UI_FONT_PT` で上書き可能。
    """
    try:
        v = int(str(os.environ.get("APP_UI_FONT_PT", "10")).strip())
        return max(8, min(v, 24))
    except Exception:
        return 10


def _configure_qt_high_dpi() -> None:
    """高解像度環境で文字やUIが小さくならないようQtの設定を行う。

    NOTE: `QApplication` 作成前に呼び出す必要がある。
    """
    # 既にユーザー側で設定されている場合は尊重する
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
    try:
        QCoreApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        QCoreApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    except Exception:
        pass


def _apply_global_ui_font(app: QApplication) -> None:
    """アプリ全体のデフォルトフォントを読みやすいサイズに補正する。"""
    min_pt = _get_min_ui_font_point_size()
    font = app.font()
    try:
        if font.pointSize() > 0:
            font.setPointSize(max(font.pointSize(), min_pt))
        else:
            font.setPointSize(min_pt)
        app.setFont(font)
    except Exception:
        pass

# ---------------------------- リソースパス解決 ----------------------------
def get_resource_path(relative_path):
    """
    開発環境とEXE環境の両方で動作するリソースパスを取得
    
    PyInstaller の仕様:
    - --onedir: sys._MEIPASS は _internal/ を指す
    - --add-data で追加したファイルは sys._MEIPASS 直下に配置される
    """
    if getattr(sys, 'frozen', False):
        # EXE環境: PyInstallerが設定した一時展開ディレクトリ
        base_path = Path(getattr(sys, '_MEIPASS', 
                                  Path(sys.executable).parent / "_internal"))
    else:
        # 開発環境: src/
        base_path = Path(__file__).parent.parent
    
    result = base_path / relative_path
    
    # デバッグ情報（本番環境では削除可）
    if not result.exists():
        print(f"[WARNING] リソースが見つかりません: {result}")
        print(f"  ベースパス: {base_path}")
        print(f"  相対パス: {relative_path}")
        
        # 代替パスを探す
        alternatives = [
            base_path / relative_path,
            Path(sys.executable).parent / relative_path,
            Path(sys.executable).parent / "_internal" / relative_path,
        ]
        
        for alt in alternatives:
            if alt.exists():
                print(f"  → 代替パスで発見: {alt}")
                return str(alt)
    
    return str(result)

# workflows ディレクトリ（category* がぶら下がる）
BASE_SCRIPTS_DIR = get_resource_path("workflows")


def get_project_root_dir() -> Path:
    """Return project root directory.

    - Dev: repo root (../.. from src/app/main.py)
    - EXE: folder containing the executable
    """
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def resolve_dialog_start_directory(value: object) -> str:
    """Resolve a dialog start directory from meta.json.

    Supported forms:
    - "reports" (special): <project_root>/reports
    - relative path: resolved against <project_root>
    - absolute path: used as-is
    """
    if value is None:
        return ""
    s = str(value).strip()
    if not s:
        return ""

    if s.lower() == "reports":
        p = get_project_root_dir() / "reports"
    else:
        p = Path(s)
        if not p.is_absolute():
            p = get_project_root_dir() / p

    try:
        p.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return str(p)

# ---------------------------- ユーティリティ ----------------------------
def show_error(parent, title, text):
    QMessageBox.critical(parent, title, text)


def read_meta_json(dir_path):
    """各 input*/process*/category*/tab* 直下の meta.json を読む（無ければ {}）"""
    meta_path = os.path.join(dir_path, "meta.json")
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}

def sanitize_for_registry(text: str) -> str:
    """
    レジストリキーとして安全な文字列に変換
    
    Args:
        text: 元の文字列
    
    Returns:
        str: サニタイズされた文字列
    """
    
    # 改行・タブを削除
    text = text.replace("\n", "").replace("\r", "").replace("\t", "")
    
    # 連続する空白をアンダースコア1つに置換（\n, \r, \t は既に削除済みなので対象外とする）
    text = re.sub(r'[^\S\r\n\t]+', '_', text)
    
    # レジストリで使えない文字を置換
    # \ / : * ? " < > |
    text = re.sub(r'[\\/:*?"<>|]', '_', text)
    
    # 前後の空白・アンダースコアを削除
    text = text.strip(' _')
    
    return text

def first_py_in(dir_path, prefer_names=("main.py", "process.py", "run.py")):
    """実行エントリ候補を返す。優先名が無ければ最初の *.py"""
    for name in prefer_names:
        p = os.path.join(dir_path, name)
        if os.path.isfile(p):
            return p
    cands = sorted(glob.glob(os.path.join(dir_path, "*.py")))
    return cands[0] if cands else None


def numeric_suffix(name, prefix):
    """'input12' → 12 のように末尾の数字を返す（無ければ None）"""
    tail = name[len(prefix):]
    return int(tail) if tail.isdigit() else None

# ---------------------------- パッケージチェック ----------------------------
def check_required_packages():
    """
    必要なパッケージがインストールされているかチェック
    
    Returns:
        tuple: (all_installed: bool, missing_packages: list, import_errors: dict)
    """
    # 必要なパッケージリスト（requirements.txtの内容を直接記述）
    REQUIRED_PACKAGES = [
        ('pandas', 'pandas'),
        ('openpyxl', 'openpyxl'),
        ('numpy', 'numpy'),
        ('PyQt5', 'PyQt5'),
        ('pyodbc', 'pyodbc'),
        ('win32com', 'pywin32'),  # pywin32はwin32comとしてimport
        ('psycopg2', 'psycopg2-binary'),  # psycopg2-binaryはpsycopg2としてimport
        ('sqlalchemy', 'sqlalchemy'),
    ]
    
    missing_packages = []
    import_errors = {}
    
    for import_name, package_name in REQUIRED_PACKAGES:
        try:
            __import__(import_name)
        except ImportError as e:
            missing_packages.append(package_name)
            import_errors[package_name] = str(e)
    
    all_installed = len(missing_packages) == 0
    
    return all_installed, missing_packages, import_errors


def show_package_check_dialog(parent, missing_packages, import_errors):
    """
    パッケージ不足を通知するダイアログを表示
    
    Args:
        parent: 親ウィジェット
        missing_packages: 不足しているパッケージのリスト
        import_errors: インポートエラーの詳細
    """
    error_details = "\n".join([
        f"• {pkg}\n  エラー: {import_errors.get(pkg, '不明')}" 
        for pkg in missing_packages
    ])
    
    msg = QMessageBox(parent)
    msg.setIcon(QMessageBox.Critical)
    msg.setWindowTitle("必要なパッケージが不足しています")
    msg.setText(
        "以下のパッケージがインストールされていません：\n\n"
        f"{error_details}\n\n"
        "アプリケーションが正常に動作しない可能性があります。"
    )
    msg.setInformativeText(
        "インストールコマンド:\n"
        f"pip install {' '.join(missing_packages)}"
    )
    msg.setDetailedText(
        "requirements.txt の内容:\n" +
        "\n".join(missing_packages)
    )
    msg.setStandardButtons(QMessageBox.Ok)
    msg.exec_()

# ---------------------------- プロセス実行管理 ----------------------------
class ProcessExecutor:
    """
    プロセス実行を環境に応じて最適化するクラス
    開発環境とEXE環境の両方で動作する
    """
    
    @staticmethod
    def is_frozen():
        """PyInstallerでビルドされた環境かどうか判定"""
        return getattr(sys, 'frozen', False)
    
    @staticmethod
    def get_app_dir():
        """アプリケーションのルートディレクトリを取得"""
        if ProcessExecutor.is_frozen():
            # EXE環境: EXEファイルがあるディレクトリ
            return Path(sys.executable).parent
        else:
            # 開発環境: main.pyがあるディレクトリ
            return Path(__file__).parent
    
    @staticmethod
    def get_python_executable():
        """実行環境に応じた適切なPythonインタープリタを返す"""
        if ProcessExecutor.is_frozen():
            # EXE環境: 埋め込みPythonを使用
            app_dir = ProcessExecutor.get_app_dir()
            embedded_python = app_dir / 'python_embedded' / 'python.exe'
            
            if embedded_python.exists():
                return str(embedded_python)
            else:
                # フォールバック: システムPython（非推奨）
                import shutil
                system_python = shutil.which('python')
                if system_python:
                    print(f"警告: 埋め込みPythonが見つからないため、システムPythonを使用します: {system_python}")
                    return system_python
                
                raise FileNotFoundError(
                    f"Pythonインタープリタが見つかりません。\n"
                    f"期待されるパス: {embedded_python}\n"
                    f"python_embeddedフォルダが正しく配置されているか確認してください。"
                )
        else:
            # 開発環境: 現在のPythonインタープリタ
            return sys.executable
    
    @classmethod
    def start_process(cls, process_obj, script_path, args):
        """
        QProcessを環境対応で起動
        
        Args:
            process_obj: QProcessオブジェクト
            script_path: 実行するPythonスクリプトのパス
            args: スクリプトに渡す引数のリスト
        
        Raises:
            FileNotFoundError: Pythonインタープリタが見つからない場合
            RuntimeError: プロセス起動に失敗した場合
        """
        try:
            python_exec = cls.get_python_executable()
            
            # デバッグ情報
            if cls.is_frozen():
                print(f"[DEBUG] EXE環境で実行")
                print(f"[DEBUG] Python実行ファイル: {python_exec}")
            else:
                print(f"[DEBUG] 開発環境で実行")
                print(f"[DEBUG] Python実行ファイル: {python_exec}")
            
            print(f"[DEBUG] スクリプト: {script_path}")
            print(f"[DEBUG] 引数: {args[:100]}..." if len(str(args)) > 100 else f"[DEBUG] 引数: {args}")
            
            # プロセス起動
            process_obj.start(python_exec, [script_path] + args)
            
            # 起動待機（最大3秒）
            if not process_obj.waitForStarted(3000):
                raise RuntimeError(
                    f"プロセスの起動がタイムアウトしました。\n"
                    f"Python: {python_exec}\n"
                    f"スクリプト: {script_path}"
                )
            
        except FileNotFoundError as e:
            raise FileNotFoundError(f"Python実行環境エラー: {e}")
        except Exception as e:
            raise RuntimeError(f"プロセス起動エラー: {e}")
    
    @classmethod
    def verify_environment(cls):
        """
        実行環境を検証してレポートを返す
        
        Returns:
            dict: 環境情報の辞書
        """
        info = {
            "is_frozen": cls.is_frozen(),
            "app_dir": str(cls.get_app_dir()),
            "python_executable": None,
            "python_version": sys.version,
            "embedded_python_exists": False,
            "errors": []
        }
        
        try:
            python_exec = cls.get_python_executable()
            info["python_executable"] = python_exec
            
            if cls.is_frozen():
                embedded_path = cls.get_app_dir() / 'python_embedded' / 'python.exe'
                info["embedded_python_exists"] = embedded_path.exists()
                
                if not info["embedded_python_exists"]:
                    info["errors"].append(f"埋め込みPythonが見つかりません: {embedded_path}")
            
        except Exception as e:
            info["errors"].append(str(e))
        
        return info

# ------------------------------ D&D領域 ------------------------------
class DropArea(QLabel):
    """
    ドラッグ＆ドロップ or ファイル選択によるファイル入力エリア
    """
    # ★★★ クラス変数として共有設定オブジェクトを用意 ★★★
    # Shared QSettings instance used as a singleton across all DropArea instances.
    _settings = None
    
    def __init__(self, title: str, subtitle: str = "", 
                 accept_exts: list = None, min_height: int = 120, 
                 unique_id: str = None, parent=None):  # ★unique_id追加
        super().__init__(parent)
        self.title = title
        self.subtitle = subtitle
        self.accept_exts = accept_exts or []
        self.dropped_files = []

        # Optional: right-click context menu action (configured by meta.json)
        self._context_menu_label = None
        self._context_menu_callback = None
        
        # ★★★ 設定オブジェクトの初期化（初回のみ）★★★
        if DropArea._settings is None:
            DropArea._settings = QSettings("dividend-sentinel", "dividend-sentinel-app")
        
        if unique_id:
            self.unique_id = sanitize_for_registry(unique_id)
        else:
            self.unique_id = f"default_{id(self)}"
        
        self.settings_key = f"last_directory/{self.unique_id}"
        
        # ★★★ 前回のディレクトリを復元 ★★★
        self.last_directory = DropArea._settings.value(self.settings_key, "")
        
        # タイトル・サブタイトルラベル（外部配置用）
        self.title_label = QLabel(title)
        self.title_label.setStyleSheet("font-weight:600;")
        
        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setStyleSheet("color: gray; font-size: 11px;")
        
        # ドロップエリア本体の設定
        self.setMinimumHeight(min_height)
        self.setFrameStyle(QLabel.Box)
        self.setAlignment(Qt.AlignCenter)
        self.setAcceptDrops(True)
        self._update_display()

        # Right-click context menu
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu_requested)
        
        # ★★★ ファイル選択ボタンを追加 ★★★
        self.select_button = QPushButton("📁 ファイルを選択")
        self.select_button.clicked.connect(self._open_file_dialog)
        self.select_button.setMaximumWidth(150)

    def set_context_menu_action(self, label: str, callback) -> None:
        self._context_menu_label = str(label) if label else None
        self._context_menu_callback = callback

    def _on_context_menu_requested(self, pos: QPoint) -> None:
        if not self._context_menu_label or not self._context_menu_callback:
            return
        # 何も選択されていない場合は何もしない
        if not self.dropped_files:
            return
        menu = QMenu(self)
        action = menu.addAction(self._context_menu_label)

        def _run():
            try:
                self._context_menu_callback()
            except Exception:
                pass

        action.triggered.connect(_run)
        menu.exec_(self.mapToGlobal(pos))
    
    # ============================================================
    # パブリックメソッド（外部・テストから使用）
    # ============================================================
    
    def addItem(self, file_path: str):
        """
        ファイルを追加（最大1ファイル、既存は置き換え）
        """
        self.dropped_files = [file_path]
        
        # ★★★ 最後に開いたディレクトリを更新（メモリ上のみ）★★★
        if file_path:
            self.last_directory = os.path.dirname(file_path)
            # ★★★ 設定オブジェクトに保存（ディスク書き込みはアプリ終了時）★★★
            DropArea._settings.setValue(self.settings_key, self.last_directory)
        
        self._update_display()
    
    def files(self) -> list:
        """
        現在のファイルリストを取得
        """
        return self.dropped_files.copy()
    
    def count(self) -> int:
        """
        ファイル数を取得
        """
        return len(self.dropped_files)
    
    def clear(self):
        """
        ファイルリストをクリア
        """
        self.dropped_files = []
        self._update_display()
    
    @classmethod
    def save_settings(cls):
        """
        ★★★ 設定をディスクに保存（アプリ終了時に呼ぶ）★★★
        """
        if cls._settings:
            cls._settings.sync()
    
    # ============================================================
    # 内部メソッド
    # ============================================================
    
    def _open_file_dialog(self):
        """ファイル選択ダイアログを開く"""
        # 拡張子フィルタの作成
        if self.accept_exts:
            exts_str = " ".join([f"*{ext}" for ext in self.accept_exts])
            filter_str = f"対応ファイル ({exts_str});;すべてのファイル (*)"
        else:
            filter_str = "すべてのファイル (*)"
        
        # ★★★ 最後に開いたディレクトリから開始 ★★★
        start_directory = self.last_directory if self.last_directory else ""
        
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "ファイルを選択",
            start_directory,
            filter_str
        )
        
        if file_path:
            # ★★★ addItem()を使用（自動的にlast_directoryも更新される）★★★
            self.addItem(file_path)
    
    def _update_display(self):
        """表示内容を更新"""
        if self.dropped_files:
            file_name = os.path.basename(self.dropped_files[0])
            self.setText(f"✓ {file_name}")
            self.setStyleSheet("""
                QLabel {
                    background-color: #e8f5e9;
                    border: 2px solid #4caf50;
                    border-radius: 5px;
                    padding: 10px;
                    color: #2e7d32;
                    font-weight: bold;
                }
            """)
        else:
            accept_text = f"({', '.join(self.accept_exts)})" if self.accept_exts else ""
            self.setText(f"ここにファイルをドロップ\n{accept_text}")
            self.setStyleSheet("""
                QLabel {
                    background-color: #f5f5f5;
                    border: 2px dashed #ccc;
                    border-radius: 5px;
                    color: #999;
                }
            """)
    
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.setStyleSheet("""
                QLabel {
                    background-color: #e3f2fd;
                    border: 2px dashed #2196f3;
                    border-radius: 5px;
                    color: #1976d2;
                }
            """)
    
    def dragLeaveEvent(self, event):
        self._update_display()
    
    def dropEvent(self, event):
        all_files = [u.toLocalFile() for u in event.mimeData().urls()]
        
        # 拡張子チェック
        valid_files = []
        rejected_files = []
        
        if self.accept_exts:
            for f in all_files:
                if any(f.lower().endswith(ext) for ext in self.accept_exts):
                    valid_files.append(f)
                else:
                    rejected_files.append(f)
        else:
            valid_files = all_files
        
        # ★★★ 拒否されたファイルがある場合の警告 ★★★
        if rejected_files:
            rejected_names = "\n".join([os.path.basename(f) for f in rejected_files])
            accepted_exts = ", ".join(self.accept_exts)
            QMessageBox.warning(
                self,
                "対応していないファイル形式",
                f"以下のファイルは対応していない形式のため無視されました：\n\n{rejected_names}\n\n"
                f"対応形式：{accepted_exts}"
            )
        
        # ★★★ 有効なファイルがある場合のみ処理 ★★★
        if valid_files:
            if len(valid_files) > 1:
                QMessageBox.information(
                    self,
                    "複数ファイルがドロップされました",
                    "複数のファイルがドロップされましたが、最初の1つのみが使用されます。"
                )
            # ★★★ addItem()を使用（自動的にlast_directoryも更新される）★★★
            self.addItem(valid_files[0])


# ------------------------------ フォルダ入力エリア ------------------------------
class FolderArea(QLabel):
    """
    フォルダのドラッグ＆ドロップ or フォルダ選択による入力エリア
    """

    _settings = None

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        accept_exts: Optional[list] = None,
        min_height: int = 120,
        unique_id: Optional[str] = None,
        default_start_directory: Optional[str] = None,
        parent=None,
    ):
        super().__init__(parent)

        self.title = title
        self.subtitle = subtitle
        self.selected_folder = ""
        self.accept_exts = [str(e).lower() for e in (accept_exts or [])]

        # Optional: right-click context menu action (configured by meta.json)
        self._context_menu_label = None
        self._context_menu_callback = None

        # ★★★ 設定オブジェクトの初期化（初回のみ）★★★
        if FolderArea._settings is None:
            FolderArea._settings = QSettings("dividend-sentinel", "dividend-sentinel-app")

        if unique_id:
            self.unique_id = sanitize_for_registry(unique_id)
        else:
            self.unique_id = f"default_{id(self)}"

        self.settings_key = f"last_directory/{self.unique_id}"

        # ★★★ 前回のディレクトリを復元 ★★★
        self.last_directory = FolderArea._settings.value(self.settings_key, "")

        # meta.json で指定された初期フォルダ（last_directory が無い場合のみ利用）
        self.default_start_directory = str(default_start_directory).strip() if default_start_directory else ""

        # タイトル・サブタイトルラベル（外部配置用）
        self.title_label = QLabel(title)
        self.title_label.setStyleSheet("font-weight:600;")

        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setStyleSheet("color: gray; font-size: 11px;")

        # フォルダ入力エリア本体の設定
        self.setMinimumHeight(min_height)
        self.setFrameStyle(QLabel.Box)
        self.setAlignment(Qt.AlignCenter)
        self.setAcceptDrops(True)
        self._update_display()

        # Right-click context menu
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu_requested)

        # ★★★ フォルダ選択ボタンを追加 ★★★
        self.select_button = QPushButton("📁 フォルダを選択")
        self.select_button.clicked.connect(self._open_folder_dialog)
        self.select_button.setMaximumWidth(150)

    def set_context_menu_action(self, label: str, callback) -> None:
        self._context_menu_label = str(label) if label else None
        self._context_menu_callback = callback

    def _on_context_menu_requested(self, pos: QPoint) -> None:
        if not self._context_menu_label or not self._context_menu_callback:
            return
        # 何も選択されていない場合は何もしない
        if not str(self.selected_folder or "").strip():
            return
        menu = QMenu(self)
        action = menu.addAction(self._context_menu_label)

        def _run():
            try:
                self._context_menu_callback()
            except Exception:
                pass

        action.triggered.connect(_run)
        menu.exec_(self.mapToGlobal(pos))

    def setFolder(self, folder_path: str):
        """フォルダを設定"""
        self.selected_folder = folder_path or ""

        if self.selected_folder:
            self.last_directory = self.selected_folder
            FolderArea._settings.setValue(self.settings_key, self.last_directory)

        self._update_display()

    def folder(self) -> str:
        """現在選択されているフォルダパスを返す"""
        return self.selected_folder

    def clear(self):
        """選択状態をクリア"""
        self.selected_folder = ""
        self._update_display()

    @classmethod
    def save_settings(cls):
        if cls._settings:
            cls._settings.sync()

    def _open_folder_dialog(self):
        """フォルダ選択ダイアログを開く"""
        # Start directory priority:
        # 1) currently selected folder (if any)
        # 2) meta.json specified default (dialog_start_dir)
        # 3) persisted last_directory (QSettings)
        start_directory = (
            self.selected_folder
            if str(self.selected_folder or "").strip()
            else (self.default_start_directory or self.last_directory or "")
        )
        # Windowsのネイティブ「フォルダ選択」は中身（ファイル）が見えないため、
        # Qtの非ネイティブダイアログで「フォルダ選択 + ファイル表示」を実現する。
        dlg = QFileDialog(self, "フォルダを選択", start_directory)
        dlg.setOption(QFileDialog.DontUseNativeDialog, True)
        dlg.setFileMode(QFileDialog.Directory)
        # フォルダ選択のまま、フォルダ内ファイル（Excelなど）を表示する
        dlg.setOption(QFileDialog.ShowDirsOnly, False)

        if self.accept_exts:
            exts_str = " ".join([f"*{ext}" for ext in self.accept_exts])
            dlg.setNameFilters([f"対応ファイル ({exts_str})", "All files (*)"])
        else:
            dlg.setNameFilters(["Excel (*.xlsx *.xlsm *.xls)", "All files (*)"])
        dlg.setViewMode(QFileDialog.Detail)

        if dlg.exec_():
            selected = dlg.selectedFiles()
            if selected:
                self.setFolder(selected[0])

    def _update_display(self):
        """表示内容を更新"""
        if self.selected_folder:
            folder_name = os.path.basename(self.selected_folder.rstrip("\\/"))
            self.setText(f"✓ {folder_name}")
            self.setStyleSheet(
                """
                QLabel {
                    background-color: #e8f5e9;
                    border: 2px solid #4caf50;
                    border-radius: 5px;
                    padding: 10px;
                    color: #2e7d32;
                    font-weight: bold;
                }
                """
            )
        else:
            accept_text = f"({', '.join(self.accept_exts)})" if self.accept_exts else ""
            self.setText(f"ここにフォルダをドロップ\n{accept_text}")
            self.setStyleSheet(
                """
                QLabel {
                    background-color: #f5f5f5;
                    border: 2px dashed #ccc;
                    border-radius: 5px;
                    color: #999;
                }
                """
            )

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.setStyleSheet(
                """
                QLabel {
                    background-color: #e3f2fd;
                    border: 2px dashed #2196f3;
                    border-radius: 5px;
                    color: #1976d2;
                }
                """
            )

    def dragLeaveEvent(self, event):
        self._update_display()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls()]

        # フォルダのみを許可（複数なら先頭のみ使用）
        folder_paths = [p for p in paths if p and os.path.isdir(p)]

        if not folder_paths:
            QMessageBox.warning(
                self,
                "対応していない入力",
                "フォルダのみ指定できます。フォルダをドロップしてください。",
            )
            self._update_display()
            return

        if len(folder_paths) > 1:
            QMessageBox.information(
                self,
                "複数フォルダがドロップされました",
                "複数のフォルダがドロップされましたが、最初の1つのみが使用されます。",
            )

        self.setFolder(folder_paths[0])
    

# ------------------------------ テキスト入力エリア ------------------------------
class TextInputArea(QWidget):
    """
    テキスト入力用のウィジェット
    """
    def __init__(self, title: str, subtitle: str = "", input_type: str = "text", 
                 placeholder: str = "", parent=None):
        super().__init__(parent)
        self.input_type = input_type
        
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        self.title_label = QLabel(title)
        self.title_label.setStyleSheet("font-weight:600;")
        layout.addWidget(self.title_label)
        
        if subtitle:
            self.subtitle_label = QLabel(subtitle)
            self.subtitle_label.setStyleSheet("color: gray; font-size: 11px;")
            layout.addWidget(self.subtitle_label)
        
        # テキスト入力フィールドを作成
        self.input_widget = QLineEdit()
        self.input_widget.setPlaceholderText(placeholder)
        self.input_widget.setMinimumHeight(30)
        
        layout.addWidget(self.input_widget)
    
    def get_value(self):
        """入力値を取得"""
        return self.input_widget.text()
    
    def set_value(self, value):
        """値を設定"""
        self.input_widget.setText(value)
    
    def clear_value(self):
        """値をクリア"""
        self.input_widget.clear()


# ------------------------------ ドロップダウン入力エリア ------------------------------
class DropdownInputArea(QWidget):
    """
    ドロップダウン選択用のウィジェット
    """
    def __init__(self, title: str, subtitle: str = "", 
                 options: list = None, parent=None):
        super().__init__(parent)
        self.options = options or []

        # If a value is set before options are loaded (e.g., cross-tab sync),
        # keep it and apply once options are available.
        self._pending_value: Optional[str] = None

        # Optional: right-click context menu action (configured by meta.json)
        self._context_menu_label = None
        self._context_menu_callback = None
        
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        self.title_label = QLabel(title)
        self.title_label.setStyleSheet("font-weight:600;")
        layout.addWidget(self.title_label)
        
        if subtitle:
            self.subtitle_label = QLabel(subtitle)
            self.subtitle_label.setStyleSheet("color: gray; font-size: 11px;")
            layout.addWidget(self.subtitle_label)
        
        # ドロップダウン作成
        self.combo_box = QComboBox()
        self.combo_box.setMinimumHeight(30)

        # 複数行(\n)表示をポップアップ側で正しく描画する
        class _MultiLineComboDelegate(QStyledItemDelegate):
            def paint(self, painter, option, index):
                opt = option
                text = index.data() or ""

                style = opt.widget.style() if opt.widget else QApplication.style()
                style.drawPrimitive(QStyle.PE_PanelItemViewItem, opt, painter, opt.widget)

                if opt.state & QStyle.State_Selected:
                    painter.fillRect(opt.rect, opt.palette.highlight())

                doc = QTextDocument()
                doc.setDefaultFont(opt.font)
                doc.setPlainText(text)
                doc.setTextWidth(opt.rect.width())

                ctx = QAbstractTextDocumentLayout.PaintContext()
                if opt.state & QStyle.State_Selected:
                    ctx.palette.setColor(ctx.palette.Text, opt.palette.highlightedText().color())
                else:
                    ctx.palette.setColor(ctx.palette.Text, opt.palette.text().color())

                painter.save()
                painter.translate(opt.rect.topLeft())
                doc.documentLayout().draw(painter, ctx)
                painter.restore()

            def sizeHint(self, option, index):
                text = index.data() or ""
                doc = QTextDocument()
                doc.setDefaultFont(option.font)
                doc.setPlainText(text)
                width = option.rect.width() if option.rect.width() > 0 else 700
                doc.setTextWidth(width)
                size = doc.size().toSize()
                size.setHeight(max(size.height(), 24))
                return size

        view = QListView()
        view.setWordWrap(True)
        view.setUniformItemSizes(False)
        self.combo_box.setView(view)
        self.combo_box.view().setItemDelegate(_MultiLineComboDelegate(self.combo_box.view()))

        # Right-click context menu (Windows Explorer style)
        self.combo_box.setContextMenuPolicy(Qt.CustomContextMenu)
        self.combo_box.customContextMenuRequested.connect(self._on_context_menu_requested)
        
        # オプション設定
        if self.options:
            self.combo_box.addItems(self.options)
        
        layout.addWidget(self.combo_box)

    def set_context_menu_action(self, label: str, callback) -> None:
        """右クリックメニューに 1 アクションを設定する。

        - label: 表示文字列
        - callback: 選択時に呼ぶ関数（引数なし）
        """
        self._context_menu_label = str(label) if label else None
        self._context_menu_callback = callback

    def _on_context_menu_requested(self, pos: QPoint) -> None:
        if not self._context_menu_label or not self._context_menu_callback:
            return
        # 何も選択されていない（空表示）の場合は何もしない
        try:
            current = self.get_value()
        except Exception:
            current = ""
        if not str(current or "").strip():
            return

        menu = QMenu(self.combo_box)
        action = menu.addAction(self._context_menu_label)

        def _run():
            try:
                self._context_menu_callback()
            except Exception:
                # UI側で握りつぶす（詳細はログに出す運用が多いため）
                pass

        action.triggered.connect(_run)
        menu.exec_(self.combo_box.mapToGlobal(pos))
    
    def get_value(self):
        """選択された値を取得"""
        return self.combo_box.currentText()
    
    def set_value(self, value):
        """値を設定"""
        v = str(value)
        index = self.combo_box.findText(v)
        if index >= 0:
            self.combo_box.setCurrentIndex(index)
            self._pending_value = None
        else:
            # options are not loaded yet or value is not in the current list
            self._pending_value = v
    
    def set_options(self, options):
        """オプションを動的に設定"""
        prev = ""
        try:
            prev = self.combo_box.currentText()
        except Exception:
            prev = ""
        self.combo_box.clear()
        self.options = options
        self.combo_box.addItems(options)

        # Prefer pending synced value, otherwise try to restore previous selection.
        if self._pending_value:
            self.set_value(self._pending_value)
        elif str(prev or "").strip():
            self.set_value(prev)
    
    def clear_value(self):
        """値をクリア"""
        self._pending_value = None
        self.combo_box.setCurrentIndex(0)


# ------------------------------ ラジオボタン入力エリア ------------------------------
class RadioInputArea(QWidget):
    """ラジオボタン（単一選択）入力用のウィジェット。"""

    selectionChanged = pyqtSignal(str)

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        options: Optional[list] = None,
        *,
        min_height: int = 60,
        parent=None,
    ):
        super().__init__(parent)
        self.options = list(options or [])

        self._buttons_by_label: dict[str, QRadioButton] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._group.buttonToggled.connect(self._on_button_toggled)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.title_label = QLabel(title)
        self.title_label.setStyleSheet("font-weight:600;")
        layout.addWidget(self.title_label)

        if subtitle:
            self.subtitle_label = QLabel(subtitle)
            self.subtitle_label.setStyleSheet("color: gray; font-size: 11px;")
            layout.addWidget(self.subtitle_label)

        # Radioボタンが多い場合でもUIが破綻しにくいよう内部スクロールにする
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.NoFrame)
        # NOTE: 選択肢が少ない場合に余白が大きく見えないよう、控えめなデフォルトにする。
        #       meta.json から min_height を渡して調整可能。
        self._scroll.setMinimumHeight(max(0, int(min_height)))
        layout.addWidget(self._scroll)

        self._container = QWidget()
        self._scroll.setWidget(self._container)
        self._container_layout = QVBoxLayout(self._container)
        self._container_layout.setContentsMargins(0, 0, 0, 0)
        self._container_layout.setSpacing(6)

        self.set_options(self.options)

    def _on_button_toggled(self, button, checked: bool) -> None:
        if not checked:
            return
        try:
            text = button.text() if button is not None else ""
        except Exception:
            text = ""
        self.selectionChanged.emit(str(text))

    def set_options(self, options: list) -> None:
        self.options = list(options or [])

        # clear
        for btn in list(self._buttons_by_label.values()):
            try:
                self._group.removeButton(btn)
            except Exception:
                pass
            try:
                btn.setParent(None)
                btn.deleteLater()
            except Exception:
                pass
        self._buttons_by_label.clear()

        # build
        first_button: Optional[QRadioButton] = None
        for opt in self.options:
            label = str(opt)
            btn = QRadioButton(label)
            self._group.addButton(btn)
            self._container_layout.addWidget(btn)
            self._buttons_by_label[label] = btn
            if first_button is None:
                first_button = btn

        # default selection: first item (matches dropdown behavior)
        if first_button is not None:
            try:
                first_button.setChecked(True)
            except Exception:
                pass

    def get_value(self) -> str:
        btn = self._group.checkedButton()
        return btn.text() if btn is not None else ""

    def set_value(self, value: str) -> None:
        key = str(value)
        btn = self._buttons_by_label.get(key)
        if btn is not None:
            btn.setChecked(True)

    def clear_value(self) -> None:
        # clear selection (exclusive group), fallback to first
        try:
            btn = self._group.checkedButton()
            if btn is not None:
                btn.setAutoExclusive(False)
                btn.setChecked(False)
                btn.setAutoExclusive(True)
        except Exception:
            pass
        # keep behavior consistent: select first if exists
        if self.options:
            self.set_value(self.options[0])


# ------------------------------ ツリー入力エリア ------------------------------
class TreeInputArea(QWidget):
    """チェックボックス付きツリー入力。

    meta.json 例:
    {
      "type": "tree",
      "name": "export_targets",
      "title": "出力対象",
      "subtitle": "チェックで出力対象を指定",
      "expand_all": true,
      "items": [
        {"label": "長崎モバイル", "value": "nagasaki", "checked": true,
         "children": [
                     {"label": "基月データ", "value": "nagasaki.data", "checked": true},
           {"label": "計算", "value": "nagasaki.calc", "checked": true}
         ]}
      ]
    }
    """

    def __init__(self, title: str, subtitle: str = "", items: Optional[list] = None, *, expand_all: bool = True, parent=None):
        super().__init__(parent)
        self._items = items or []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.title_label = QLabel(title)
        self.title_label.setStyleSheet("font-weight:600;")
        layout.addWidget(self.title_label)

        if subtitle:
            self.subtitle_label = QLabel(subtitle)
            self.subtitle_label.setStyleSheet("color: gray; font-size: 11px;")
            layout.addWidget(self.subtitle_label)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setMinimumHeight(120)
        layout.addWidget(self.tree)

        self._build_tree(self._items)
        if expand_all:
            self.tree.expandAll()

    def _build_tree(self, items: list) -> None:
        self.tree.clear()
        for node in items:
            item = self._make_item(node)
            self.tree.addTopLevelItem(item)

    def _make_item(self, node: dict) -> QTreeWidgetItem:
        label = str(node.get("label", ""))
        value = node.get("value", None)
        checked = bool(node.get("checked", False))
        children = node.get("children", []) or []

        item = QTreeWidgetItem([label])
        # user-checkable
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
        # store the value
        if value is not None:
            item.setData(0, Qt.UserRole, value)

        if children:
            # Enable tri-state behavior for parents
            item.setFlags(item.flags() | Qt.ItemIsTristate)
            for child in children:
                item.addChild(self._make_item(child))

        return item

    def get_value(self) -> list:
        """選択（チェック）された value を深さ優先で返す。

        - 子がある場合は「葉（子なし）」を優先して返す。
        - 子が無いノードはそのノード自身を対象にする。
        """

        selected: list = []

        def walk(item: QTreeWidgetItem) -> None:
            child_count = item.childCount()
            if child_count == 0:
                if item.checkState(0) == Qt.Checked:
                    v = item.data(0, Qt.UserRole)
                    if v is not None:
                        selected.append(v)
                return
            for i in range(child_count):
                walk(item.child(i))

        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))

        return selected


# --------------------------- ログ表示エリア ---------------------------
class LogViewer(QTextEdit):
    """プロセス実行ログを表示するエリア"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMinimumHeight(200)
        
        # フォント設定
        mono_pt = max(_get_min_ui_font_point_size(), 10)
        font = QFont("Consolas", mono_pt)
        if not font.exactMatch():
            font = QFont("Courier New", mono_pt)
        self.setFont(font)
        
        # スタイル設定
        self.setStyleSheet("""
            QTextEdit {
                background-color: #1e1e1e;
                color: #d4d4d4;
                border: 1px solid #3c3c3c;
            }
        """)
    
    def append_log(self, text, color="#d4d4d4"):
        """ログを追加"""
        self.setTextColor(QColor(color))
        self.append(text)
        self.moveCursor(QTextCursor.End)
    
    def append_error(self, text):
        """エラーログを追加（赤色）"""
        self.append_log(text, "#f48771")
    
    def append_success(self, text):
        """成功ログを追加（緑色）"""
        self.append_log(text, "#4ec9b0")
    
    def append_info(self, text):
        """情報ログを追加（青色）"""
        self.append_log(text, "#569cd6")
    
    def clear_log(self):
        """ログをクリア"""
        self.clear()


# --------------------------- カテゴリ・タブ管理 ---------------------------
class TabManager:
    """
    workflows/ 以下の category* > tab* をスキャン
    2段構造でカテゴリとタブを管理
    """
    def __init__(self, base_dir=BASE_SCRIPTS_DIR):
        self.base_dir = base_dir
        self.categories = OrderedDict()  # category_num -> {meta, tabs{}}

    def scan(self):
        print(f"\n{'='*60}")
        print(f"[TabManager] ワークフロースキャン開始")
        print(f"{'='*60}")
        print(f"スキャン対象: {self.base_dir}")
        print(f"ディレクトリ存在: {os.path.isdir(self.base_dir)}")
        
        self.categories.clear()
        if not os.path.isdir(self.base_dir):
            print(f"[ERROR] ワークフローディレクトリが見つかりません: {self.base_dir}")
            return
        
        # ディレクトリ内容を表示
        try:
            contents = os.listdir(self.base_dir)
            print(f"ディレクトリ内容 ({len(contents)}件):")
            for item in contents:
                item_path = os.path.join(self.base_dir, item)
                item_type = "DIR" if os.path.isdir(item_path) else "FILE"
                print(f"  [{item_type}] {item}")
        except Exception as e:
            print(f"[ERROR] ディレクトリ読み込みエラー: {e}")
        
        print(f"{'='*60}\n")
    
        # category* ディレクトリを探す
        for cat_name in os.listdir(self.base_dir):
            cat_full = os.path.join(self.base_dir, cat_name)
            if not os.path.isdir(cat_full):
                continue
            
            if cat_name.startswith("category"):
                cat_num = numeric_suffix(cat_name, "category")
                if cat_num is None:
                    continue
                
                # カテゴリのメタ情報
                cat_meta = read_meta_json(cat_full)
                
                # カテゴリ内の tab* を収集
                tabs = OrderedDict()
                
                for tab_name in os.listdir(cat_full):
                    tab_full = os.path.join(cat_full, tab_name)
                    if not os.path.isdir(tab_full):
                        continue
                    
                    if tab_name.startswith("tab"):
                        tab_num = numeric_suffix(tab_name, "tab")
                        if tab_num is None:
                            continue
                        
                        # タブのメタ情報
                        tab_meta = read_meta_json(tab_full)
                        
                        # タブ内の input* と process* を収集
                        inputs = OrderedDict()
                        processes = OrderedDict()
                        
                        for sub_name in os.listdir(tab_full):
                            sub_full = os.path.join(tab_full, sub_name)
                            if not os.path.isdir(sub_full):
                                continue
                            
                            if sub_name.startswith("input"):
                                inp_num = numeric_suffix(sub_name, "input")
                                if inp_num is None:
                                    continue
                                meta = read_meta_json(sub_full)
                                inputs[inp_num] = {
                                    "dir": sub_full,
                                    "meta": meta,
                                }
                            
                            elif sub_name.startswith("process"):
                                proc_num = numeric_suffix(sub_name, "process")
                                if proc_num is None:
                                    continue
                                meta = read_meta_json(sub_full)
                                entry = first_py_in(sub_full, prefer_names=("main.py", "process.py", "run.py"))
                                processes[proc_num] = {
                                    "dir": sub_full,
                                    "meta": meta,
                                    "entry": entry,
                                }
                        
                        # 数字順に整列
                        inputs = OrderedDict(sorted(inputs.items(), key=lambda kv: kv[0]))
                        processes = OrderedDict(sorted(processes.items(), key=lambda kv: kv[0]))
                        
                        tabs[tab_num] = {
                            "dir": tab_full,
                            "meta": tab_meta,
                            "inputs": inputs,
                            "processes": processes,
                        }
                
                # タブを数字順に整列
                tabs = OrderedDict(sorted(tabs.items(), key=lambda kv: kv[0]))
                
                self.categories[cat_num] = {
                    "dir": cat_full,
                    "meta": cat_meta,
                    "tabs": tabs,
                }
        
        # カテゴリを数字順に整列
        self.categories = OrderedDict(sorted(self.categories.items(), key=lambda kv: kv[0]))


# --------------------------- タブコンテンツ ---------------------------
class AutoWidthTabBar(QTabBar):
    """
    タブのテキスト幅に応じてタブ幅を可変にしつつ、
    余白(ゲタ)を一定量足す QTabBar
    """
    def __init__(self, extra_width=40, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._extra_width = extra_width  # 左右トータルで足したい幅（px）

    def tabSizeHint(self, index):
        # まずは親クラスのサイズヒントをもらう
        size = super().tabSizeHint(index)

        # テキスト幅を計測
        fm = self.fontMetrics()
        text = self.tabText(index)
        try:
            # Qt5.11+ なら horizontalAdvance
            text_width = fm.horizontalAdvance(text)
        except AttributeError:
            # 古い Qt5 向けのフォールバック
            text_width = fm.width(text)

        # テキスト幅 + ゲタ を計算
        wanted_width = text_width + self._extra_width

        # もともとの width より小さくならないように
        if wanted_width < size.width():
            wanted_width = size.width()

        size.setWidth(wanted_width)
        return size

class TabContent(QWidget):
    """各タブのコンテンツ（input領域とprocessボタン）"""
    def __init__(self, tab_info, parent_window, parent=None):
        super().__init__(parent)
        self.tab_info = tab_info
        self.parent_window = parent_window
        self.drop_areas = OrderedDict()
        self.folder_areas = OrderedDict()
        self.text_inputs = OrderedDict()
        self.dropdown_inputs = OrderedDict()
        self.radio_inputs = OrderedDict()
        self.tree_inputs = OrderedDict()
        self.input_containers = OrderedDict()  # input_num -> QWidget container (for show/hide)
        self.input_metadata = OrderedDict()  # Store metadata for each input
        
        self._init_ui()

    @staticmethod
    def _datetime_default_value_for_dropdown_name(name: str, now: Optional[datetime] = None) -> Optional[str]:
        """meta.json の input.name に応じて、現在日時から dropdown の初期値を計算する。

        対象:
        - fiscal_year_selection: 4月開始の会計年度（例: 2026/01 は 2025）
        - month_selection: 現在月（"1"〜"12"）
        - quarter_selection: 1Q=4〜6月, 2Q=7〜9月, 3Q=10〜12月, 4Q=1〜3月
        """
        n = str(name or "").strip()
        if not n:
            return None

        now_dt = now or datetime.now()
        m = int(now_dt.month)
        y = int(now_dt.year)

        if n == "month_selection":
            return str(m)

        if n == "quarter_selection":
            if 4 <= m <= 6:
                return "1Q"
            if 7 <= m <= 9:
                return "2Q"
            if 10 <= m <= 12:
                return "3Q"
            return "4Q"

        if n == "fiscal_year_selection":
            fiscal_year = y if m >= 4 else (y - 1)
            return str(fiscal_year)

        return None

    def _apply_datetime_default_to_dropdown(self, dropdown_area: "DropdownInputArea", *, name: str) -> None:
        """対象 dropdown の初期選択を、現在日時から設定する（該当項目が存在する場合のみ）。"""
        try:
            default_value = self._datetime_default_value_for_dropdown_name(name)
            if default_value is None:
                return
            dropdown_area.set_value(default_value)
        except Exception:
            # 初期値設定はベストエフォート
            return
    
    def _init_ui(self):
        layout = QVBoxLayout(self)
        
        # スクロール可能な入力エリア
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll.setWidget(scroll_widget)
        scroll.setMinimumHeight(250)
        
        scroll_layout = QVBoxLayout(scroll_widget)
        
        # input領域の構築
        inputs = self.tab_info.get("inputs", {})
        if not inputs:
            scroll_layout.addWidget(QLabel("input* ディレクトリが見つかりません。"))
        else:
            for num, info in inputs.items():
                meta = info["meta"] or {}
                input_type = meta.get("type", "file")
                input_name = meta.get("name", f"input{num}")

                # 各 input を丸ごと show/hide できるようにコンテナを用意
                container = QWidget()
                container_layout = QVBoxLayout(container)
                container_layout.setContentsMargins(0, 0, 0, 0)
                container_layout.setSpacing(4)
                self.input_containers[num] = container
                
                # メタデータを保存
                self.input_metadata[num] = {
                    "type": input_type,
                    "name": input_name
                }
                
                if input_type == "file":
                    # ファイルD&D領域
                    title = meta.get("title", f"D&D領域{num}")
                    subtitle = meta.get("subtitle", "例：ここに処理対象ファイルをドロップ")
                    accept_exts = [e.lower() for e in meta.get("accept_extensions", [])]
                    min_height = meta.get("min_height", 120)
                    
                    # ★★★ unique_idを生成（タブ名 + input番号）★★★
                    tab_meta = self.tab_info.get("meta", {})
                    tab_name = tab_meta.get("tab_label", f"tab_{id(self)}")
                    
                    # ★★★ サニタイズを適用 ★★★
                    tab_name = sanitize_for_registry(tab_name)
                    
                    unique_id = f"{tab_name}_input{num}"
                    
                    area = DropArea(
                        title=title, 
                        subtitle=subtitle, 
                        accept_exts=accept_exts, 
                        min_height=min_height,
                        unique_id=unique_id
                    )

                    # Optional: right-click context menu to run a process (configured by input meta.json)
                    ctx_proc = meta.get("context_menu_process")
                    if ctx_proc:
                        proc_num = None
                        try:
                            if isinstance(ctx_proc, int):
                                proc_num = int(ctx_proc)
                            else:
                                s = str(ctx_proc).strip()
                                if s.isdigit():
                                    proc_num = int(s)
                                elif s.startswith("process"):
                                    proc_num = numeric_suffix(s, "process")
                        except Exception:
                            proc_num = None

                        if proc_num is not None:
                            proc_info = (self.tab_info.get("processes") or {}).get(proc_num)
                            if proc_info and proc_info.get("entry"):
                                label = (proc_info.get("meta") or {}).get("button_label") or f"process{proc_num}"

                                def _cb(n=proc_num, i=proc_info):
                                    self.run_process(n, i)

                                area.set_context_menu_action(label, _cb)
                    
                    # ★★★ レイアウト構成（横並び）★★★
                    container_layout.addWidget(area.title_label)
                    container_layout.addWidget(area.subtitle_label)
                    
                    # D&D領域とボタンを横並びに配置
                    file_input_layout = QHBoxLayout()
                    file_input_layout.addWidget(area)
                    file_input_layout.addWidget(area.select_button, alignment=Qt.AlignTop)

                    container_layout.addLayout(file_input_layout)
                    scroll_layout.addWidget(container)
                    scroll_layout.addSpacing(15)  # 次の要素との間隔
                    
                    self.drop_areas[num] = area

                elif input_type == "folder":
                    # フォルダ入力領域
                    title = meta.get("title", f"フォルダ指定{num}")
                    subtitle = meta.get("subtitle", "ここにフォルダをドロップ")
                    accept_exts = [e.lower() for e in meta.get("accept_extensions", [])]
                    min_height = meta.get("min_height", 120)
                    default_start_dir = resolve_dialog_start_directory(meta.get("dialog_start_dir"))

                    # ★★★ unique_idを生成（タブ名 + input番号）★★★
                    tab_meta = self.tab_info.get("meta", {})
                    tab_name = tab_meta.get("tab_label", f"tab_{id(self)}")
                    tab_name = sanitize_for_registry(tab_name)
                    unique_id = f"{tab_name}_input{num}"

                    area = FolderArea(
                        title=title,
                        subtitle=subtitle,
                        accept_exts=accept_exts,
                        min_height=min_height,
                        unique_id=unique_id,
                        default_start_directory=default_start_dir,
                    )

                    # Optional: right-click context menu to run a process (configured by input meta.json)
                    ctx_proc = meta.get("context_menu_process")
                    if ctx_proc:
                        proc_num = None
                        try:
                            if isinstance(ctx_proc, int):
                                proc_num = int(ctx_proc)
                            else:
                                s = str(ctx_proc).strip()
                                if s.isdigit():
                                    proc_num = int(s)
                                elif s.startswith("process"):
                                    proc_num = numeric_suffix(s, "process")
                        except Exception:
                            proc_num = None

                        if proc_num is not None:
                            proc_info = (self.tab_info.get("processes") or {}).get(proc_num)
                            if proc_info and proc_info.get("entry"):
                                label = (proc_info.get("meta") or {}).get("button_label") or f"process{proc_num}"

                                def _cb(n=proc_num, i=proc_info):
                                    self.run_process(n, i)

                                area.set_context_menu_action(label, _cb)

                    container_layout.addWidget(area.title_label)
                    container_layout.addWidget(area.subtitle_label)

                    folder_input_layout = QHBoxLayout()
                    folder_input_layout.addWidget(area)
                    folder_input_layout.addWidget(area.select_button, alignment=Qt.AlignTop)

                    container_layout.addLayout(folder_input_layout)
                    scroll_layout.addWidget(container)
                    scroll_layout.addSpacing(15)

                    self.folder_areas[num] = area
                                                
                elif input_type == "text":
                    # テキスト入力領域
                    title = meta.get("title", f"入力フィールド{num}")
                    subtitle = meta.get("subtitle", "")
                    placeholder = meta.get("placeholder", "")
                    
                    text_area = TextInputArea(
                        title=title, 
                        subtitle=subtitle, 
                        input_type="text",
                        placeholder=placeholder
                    )
                    container_layout.addWidget(text_area)
                    scroll_layout.addWidget(container)
                    self.text_inputs[num] = text_area
                
                elif input_type == "dropdown":
                    # ドロップダウン領域
                    title = meta.get("title", f"選択フィールド{num}")
                    subtitle = meta.get("subtitle", "")
                    options = meta.get("options", [])
                    data_source = meta.get("data_source", None)
                    dependent_inputs = meta.get("dependent_inputs") or []
                    read_only = bool(meta.get("read_only"))
                    
                    dropdown_area = DropdownInputArea(
                        title=title,
                        subtitle=subtitle,
                        options=options
                    )

                    # meta.json の read_only: true は、UI上で完全に選択不可（グレーアウト）とする
                    if read_only:
                        try:
                            dropdown_area.combo_box.setEnabled(False)
                        except Exception:
                            pass

                    container_layout.addWidget(dropdown_area)
                    scroll_layout.addWidget(container)
                    self.dropdown_inputs[num] = dropdown_area

                    # Optional: right-click context menu to run a process (configured by input meta.json)
                    ctx_proc = meta.get("context_menu_process")
                    if ctx_proc:
                        proc_num = None
                        try:
                            if isinstance(ctx_proc, int):
                                proc_num = int(ctx_proc)
                            else:
                                s = str(ctx_proc).strip()
                                if s.isdigit():
                                    proc_num = int(s)
                                elif s.startswith("process"):
                                    proc_num = numeric_suffix(s, "process")
                        except Exception:
                            proc_num = None

                        if proc_num is not None:
                            proc_info = (self.tab_info.get("processes") or {}).get(proc_num)
                            if proc_info and proc_info.get("entry"):
                                label = (proc_info.get("meta") or {}).get("button_label") or f"process{proc_num}"

                                def _cb(n=proc_num, i=proc_info):
                                    self.run_process(n, i)

                                dropdown_area.set_context_menu_action(label, _cb)
                    
                    # data_source が指定されている場合、動的にデータを取得
                    if data_source:
                        self._load_dropdown_data(
                            dropdown_area,
                            data_source,
                            num,
                            apply_datetime_defaults=True,
                        )
                    else:
                        # meta.json name が特定値の場合は、現在日時から初期値を設定
                        self._apply_datetime_default_to_dropdown(dropdown_area, name=input_name)

                    # 他入力に依存する dropdown の場合、値変更で dropdown を再読込する。
                    # NOTE: 依存先の入力ウィジェットに直接フックする実装も可能だが、
                    #       ここではシンプルに「任意の変更 -> reload_dropdowns」を採用する。
                    if dependent_inputs:
                        try:
                            dropdown_area.combo_box.currentIndexChanged.connect(lambda _idx, _self=self: _self.reload_dropdowns())
                        except Exception:
                            pass

                elif input_type == "radio":
                    # ラジオボタン（単一選択）領域
                    title = meta.get("title", f"選択フィールド{num}")
                    subtitle = meta.get("subtitle", "")
                    options = meta.get("options", [])
                    data_source = meta.get("data_source", None)
                    min_height = meta.get("min_height", 60)

                    radio_area = RadioInputArea(
                        title=title,
                        subtitle=subtitle,
                        options=options,
                        min_height=min_height,
                    )

                    container_layout.addWidget(radio_area)
                    scroll_layout.addWidget(container)
                    self.radio_inputs[num] = radio_area

                    # data_source が指定されている場合、動的にデータを取得
                    if data_source:
                        self._load_dropdown_data(radio_area, data_source, num)

                elif input_type == "tree":
                    # チェックボックス付きツリー
                    title = meta.get("title", f"ツリー選択{num}")
                    subtitle = meta.get("subtitle", "")
                    items = meta.get("items", [])
                    expand_all = bool(meta.get("expand_all", True))

                    tree_area = TreeInputArea(
                        title=title,
                        subtitle=subtitle,
                        items=items,
                        expand_all=expand_all,
                    )

                    container_layout.addWidget(tree_area)
                    scroll_layout.addWidget(container)
                    self.tree_inputs[num] = tree_area

            # ラジオ選択に応じた入力欄の出し分け（meta.json 駆動）
            self._apply_radio_visibility_rules()
        
        scroll_layout.addStretch()
        layout.addWidget(scroll)
            
        # ★★★ processボタンの構築（一意なIDを付与）★★★
        button_layout = QHBoxLayout()
        processes = self.tab_info.get("processes", {})
        
        if not processes:
            button_layout.addWidget(QLabel("process* ディレクトリが見つかりません。"))
        else:
            for num, info in processes.items():
                entry = info["entry"]
                meta = info.get("meta") or {}
                btn_label = meta.get("button_label", f"プログラム{num}")

                # meta.json で明示的にボタンを隠す場合（例: 右クリックメニュー専用）
                if bool(meta.get("hide_button")):
                    continue
                
                btn = QPushButton(btn_label)
                btn.setEnabled(bool(entry))
                btn.clicked.connect(lambda _=False, n=num, i=info: self.run_process(n, i))
                button_layout.addWidget(btn)
                
                # ★★★ 一意なボタンIDを生成して保存 ★★★
                if bool(entry):
                    # entryパス（絶対パス）をIDとして使用
                    button_id = entry  # または os.path.normpath(entry)
                    btn.setProperty("button_id", button_id)  # Qtプロパティに保存
                    
                    # メタ情報にもIDを追加
                    meta_with_id = meta.copy()
                    meta_with_id["button_id"] = button_id
                    
                    self.parent_window.all_process_buttons.append((btn, meta_with_id))
        
        button_layout.addStretch()
        layout.addLayout(button_layout)

    def _load_dropdown_data(self, dropdown_widget, data_source, input_num=None, *, apply_datetime_defaults: bool = False):
        """DBからドロップダウンデータを取得"""
        if data_source == "db_tables":
            # DBテーブル一覧を取得
            try:
                # ★★★ lib ディレクトリのパスを取得 ★★★
                lib_path = get_resource_path("lib")
                
                if str(lib_path) not in sys.path:
                    sys.path.insert(0, str(lib_path))
                
                # パッケージとしてインポート
                from db_helper import get_table_list
                    
                # テーブル一覧を取得
                table_names = get_table_list()
                
                if not table_names:
                    dropdown_widget.set_options(["(テーブルなし)"])
                    self.parent_window.log_viewer.append_info("DB内にテーブルが見つかりませんでした")
                    return
                
                dropdown_widget.set_options(table_names)

                if apply_datetime_defaults and input_num is not None and isinstance(dropdown_widget, DropdownInputArea):
                    try:
                        inputs = self.tab_info.get("inputs", {})
                        meta = (inputs.get(input_num, {}) or {}).get("meta", {}) or {}
                        self._apply_datetime_default_to_dropdown(dropdown_widget, name=str(meta.get("name") or ""))
                    except Exception:
                        pass
                
                self.parent_window.log_viewer.append_success(
                    f"テーブル一覧を取得しました: {len(table_names)}件"
                )
                
            except Exception as e:
                self.parent_window.log_viewer.append_error(f"テーブル一覧取得エラー: {e}")
                dropdown_widget.set_options(["(エラー)"])
                import traceback
                traceback.print_exc()
    
        elif data_source == "db_table_items":
            # ★★★ 特定テーブルのアイテムをリスト化 ★★★
            try:
                # lib ディレクトリのパスを取得
                lib_path = get_resource_path("lib")
                
                if str(lib_path) not in sys.path:
                    sys.path.insert(0, str(lib_path))
                
                from db_helper import table_exists, get_table_items_with_display
                
                # ★★★ input_numが渡されていない場合のみ検索 ★★★
                if input_num is None:
                    for num, widget in self.dropdown_inputs.items():
                        if widget == dropdown_widget:
                            input_num = num
                            break
                
                if input_num is None:
                    self.parent_window.log_viewer.append_error("入力番号の特定に失敗しました")
                    dropdown_widget.set_options(["(エラー)"])
                    return
                
                # メタデータから設定を取得
                inputs = self.tab_info.get("inputs", {})
                input_info = inputs.get(input_num, {})
                meta = input_info.get("meta", {})
                config = meta.get("data_source_config", {})
                
                # 設定値の取得
                table_name = config.get("table_name")
                display_columns = config.get("display_columns", [])
                value_column = config.get("value_column", "id")
                separator = config.get("separator", " | ")
                order_by = config.get("order_by", "")
                filters_config = config.get("filters") or {}
                
                if not table_name:
                    self.parent_window.log_viewer.append_error("table_nameが指定されていません")
                    dropdown_widget.set_options(["(設定エラー)"])
                    return

                # 他入力の値でフィルタ（完全一致）
                # meta.json 例:
                #   "filters": {"data_selection": {"from_input": "data_selection"}}
                filters = {}
                if isinstance(filters_config, dict):
                    for col, spec in filters_config.items():
                        if not isinstance(spec, dict):
                            continue
                        from_input = spec.get("from_input")
                        if not from_input:
                            continue
                        val = None
                        # dropdowns
                        for _n, w in (self.dropdown_inputs or {}).items():
                            try:
                                in_meta = (inputs.get(_n, {}) or {}).get("meta", {})
                                if in_meta.get("name") == from_input:
                                    val = w.get_value()
                                    break
                            except Exception:
                                continue
                        # radios (fallback)
                        if val is None:
                            for _n, w in (self.radio_inputs or {}).items():
                                try:
                                    in_meta = (inputs.get(_n, {}) or {}).get("meta", {})
                                    if in_meta.get("name") == from_input:
                                        val = w.get_value()
                                        break
                                except Exception:
                                    continue
                        if val is None:
                            continue
                        filters[str(col)] = val
                
                # テーブル存在確認
                if not table_exists(table_name):
                    dropdown_widget.set_options(["(テーブルなし)"])
                    self.parent_window.log_viewer.append_error(f"{table_name}テーブルが見つかりません")
                    return
                
                # ★★★ ここが大幅に簡潔化！ ★★★
                options, value_map = get_table_items_with_display(
                    table_name=table_name,
                    value_column=value_column,
                    display_columns=display_columns,
                    separator=separator,
                    order_by=order_by,
                    filters=filters,
                )
                
                if len(options) == 0:
                    dropdown_widget.set_options(["(データなし)"])
                    self.parent_window.log_viewer.append_info(f"{table_name}にデータが見つかりませんでした")
                    return
                
                dropdown_widget.set_options(options)
                dropdown_widget.value_map = value_map

                if apply_datetime_defaults and input_num is not None and isinstance(dropdown_widget, DropdownInputArea):
                    try:
                        inputs = self.tab_info.get("inputs", {})
                        meta = (inputs.get(input_num, {}) or {}).get("meta", {}) or {}
                        self._apply_datetime_default_to_dropdown(dropdown_widget, name=str(meta.get("name") or ""))
                    except Exception:
                        pass
                
                self.parent_window.log_viewer.append_success(
                    f"{table_name}から{len(options)}件のアイテムを取得しました"
                )
                
            except Exception as e:
                msg = str(e)
                msg_lower = msg.lower()

                # VIEWが存在しても、参照先テーブルが削除されていると "no such table" で失敗する。
                # ユーザー目線では「データがない」状態として扱う。
                if "no such table" in msg_lower:
                    dropdown_widget.set_options(["(データなし)"])
                    self.parent_window.log_viewer.append_info(
                        f"{table_name} の参照先が見つかりません（データなし扱い）: {msg}"
                    )
                    return

                self.parent_window.log_viewer.append_error(f"テーブルアイテム取得エラー: {e}")
                dropdown_widget.set_options(["(エラー)"])
                import traceback
                traceback.print_exc()
    
    def reload_dropdowns(self):
        """
        タブが開かれたタイミングで dropdown の選択肢を再取得する
        data_source が指定されている dropdown のみ対象
        """
        inputs = self.tab_info.get("inputs", {})

        for num, dropdown_widget in self.dropdown_inputs.items():
            input_info = inputs.get(num, {})
            meta = input_info.get("meta", {})
            data_source = meta.get("data_source")

            if data_source:
                # data_source が指定されている場合のみ再取得
                self.parent_window.log_viewer.append_info(
                    f"[{meta.get('name', f'input{num}')}] 選択肢を更新"
                )
                self._load_dropdown_data(dropdown_widget, data_source, num)

        # radio も dropdown 同様に更新
        for num, radio_widget in self.radio_inputs.items():
            input_info = inputs.get(num, {})
            meta = input_info.get("meta", {})
            data_source = meta.get("data_source")
            if data_source:
                self.parent_window.log_viewer.append_info(
                    f"[{meta.get('name', f'input{num}')}] 選択肢を更新"
                )
                self._load_dropdown_data(radio_widget, data_source, num)

    def _apply_radio_visibility_rules(self) -> None:
        """choice input の meta.json で指定された toggle_visibility ルールを適用する。

        - radio / dropdown の両方に対応
        """
        inputs = self.tab_info.get("inputs", {})

        def _set_visible(input_num: int, visible: bool) -> None:
            c = self.input_containers.get(input_num)
            if c is not None:
                c.setVisible(bool(visible))

        for num, radio in self.radio_inputs.items():
            meta = (inputs.get(num, {}) or {}).get("meta", {}) or {}
            rules = meta.get("toggle_visibility")
            if not isinstance(rules, dict) or not rules:
                continue

            # union targets
            all_targets: set[int] = set()
            normalized: dict[str, list[int]] = {}
            for k, v in rules.items():
                key = str(k)
                targets: list[int] = []
                if isinstance(v, list):
                    for item in v:
                        try:
                            targets.append(int(item))
                        except Exception:
                            pass
                elif v is not None:
                    try:
                        targets.append(int(v))
                    except Exception:
                        pass
                normalized[key] = targets
                all_targets.update(targets)

            def _update(selected_label: str) -> None:
                # hide all target inputs first
                for t in all_targets:
                    _set_visible(t, False)
                # show selected targets
                for t in normalized.get(str(selected_label), []):
                    _set_visible(t, True)

            # initial
            try:
                _update(radio.get_value())
            except Exception:
                pass

            # on change
            try:
                radio.selectionChanged.connect(_update)
            except Exception:
                pass

        # dropdown も radio と同様に対応
        for num, dropdown in self.dropdown_inputs.items():
            meta = (inputs.get(num, {}) or {}).get("meta", {}) or {}
            rules = meta.get("toggle_visibility")
            if not isinstance(rules, dict) or not rules:
                continue

            all_targets: set[int] = set()
            normalized: dict[str, list[int]] = {}
            for k, v in rules.items():
                key = str(k)
                targets: list[int] = []
                if isinstance(v, list):
                    for item in v:
                        try:
                            targets.append(int(item))
                        except Exception:
                            pass
                elif v is not None:
                    try:
                        targets.append(int(v))
                    except Exception:
                        pass
                normalized[key] = targets
                all_targets.update(targets)

            def _update(selected_label: str) -> None:
                for t in all_targets:
                    _set_visible(t, False)
                for t in normalized.get(str(selected_label), []):
                    _set_visible(t, True)

            try:
                _update(dropdown.get_value())
            except Exception:
                pass

            try:
                dropdown.combo_box.currentTextChanged.connect(_update)
            except Exception:
                pass

    def gather_all_inputs(self):
        """全 input 領域のファイル・テキスト・選択値を統合（辞書形式）"""
        inputs = {}

        def _is_visible(input_num: int) -> bool:
            c = self.input_containers.get(input_num)
            # NOTE: unit tests often don't show widgets; isVisible() would be False.
            # We only want to skip inputs that are explicitly hidden by toggle rules.
            return True if c is None else (not bool(c.isHidden()))
        
        # ファイル入力を収集
        for num in self.drop_areas:
            if not _is_visible(num):
                continue
            files = self.drop_areas[num].files()
            if files:
                metadata = self.input_metadata.get(num, {})
                input_type = metadata.get("type", "file")
                input_name = metadata.get("name", f"input{num}")
                key = f"{input_type}:{input_name}"
                
                # 複数ファイルの場合はリストとして、単一ファイルの場合は文字列として
                if len(files) == 1:
                    inputs[key] = files[0]
                else:
                    inputs[key] = files
        
        # テキスト入力を収集（値がある場合のみ）
        for num in self.text_inputs:
            if not _is_visible(num):
                continue
            value = self.text_inputs[num].get_value()
            if value.strip():
                metadata = self.input_metadata.get(num, {})
                input_type = metadata.get("type", "text")
                input_name = metadata.get("name", f"input{num}")
                key = f"{input_type}:{input_name}"
                inputs[key] = value

        # フォルダ入力を収集
        for num in self.folder_areas:
            if not _is_visible(num):
                continue
            folder_path = self.folder_areas[num].folder()
            if folder_path:
                metadata = self.input_metadata.get(num, {})
                input_type = metadata.get("type", "folder")
                input_name = metadata.get("name", f"input{num}")
                key = f"{input_type}:{input_name}"
                inputs[key] = folder_path
        
        # ★★★ ドロップダウン選択を収集（修正版）★★★
        for num in self.dropdown_inputs:
            if not _is_visible(num):
                continue
            dropdown = self.dropdown_inputs[num]
            selected_text = dropdown.get_value()
            
            if selected_text:
                metadata = self.input_metadata.get(num, {})
                input_type = metadata.get("type", "dropdown")
                input_name = metadata.get("name", f"input{num}")
                key = f"{input_type}:{input_name}"
                
                # value_map (db_table_items用) または run_id_map がある場合は実際の値を渡す
                if hasattr(dropdown, 'value_map') and selected_text in dropdown.value_map:
                    inputs[key] = dropdown.value_map[selected_text]
                elif hasattr(dropdown, 'run_id_map') and selected_text in dropdown.run_id_map:
                    inputs[key] = dropdown.run_id_map[selected_text]
                else:
                    inputs[key] = selected_text

        # ラジオ選択を収集
        for num in self.radio_inputs:
            if not _is_visible(num):
                continue
            radio = self.radio_inputs[num]
            selected_text = radio.get_value()

            if selected_text:
                metadata = self.input_metadata.get(num, {})
                input_type = metadata.get("type", "radio")
                input_name = metadata.get("name", f"input{num}")
                key = f"{input_type}:{input_name}"

                if hasattr(radio, 'value_map') and selected_text in radio.value_map:
                    inputs[key] = radio.value_map[selected_text]
                elif hasattr(radio, 'run_id_map') and selected_text in radio.run_id_map:
                    inputs[key] = radio.run_id_map[selected_text]
                else:
                    inputs[key] = selected_text

        # ツリー入力を収集
        for num in self.tree_inputs:
            if not _is_visible(num):
                continue
            selected = self.tree_inputs[num].get_value()
            if selected:
                metadata = self.input_metadata.get(num, {})
                input_type = metadata.get("type", "tree")
                input_name = metadata.get("name", f"input{num}")
                key = f"{input_type}:{input_name}"
                inputs[key] = selected
            
        return inputs
    
    def run_process(self, proc_num, info):
        """プロセス実行"""
        if not info or not info["entry"]:
            self.parent_window.log_viewer.append_error(f"エラー: 実行スクリプトが見つかりません: process{proc_num}")
            show_error(self, "エラー", f"実行スクリプトが見つかりません: process{proc_num}")
            return
        
        script_path = info["entry"]
        inputs = self.gather_all_inputs()

        # 削除などの危険操作は、プロセス実行前に確認ダイアログを表示できる（meta.jsonで制御）
        meta = (info.get("meta") or {})
        if meta.get("confirm_before_run") and not hasattr(sys, '_called_from_test'):
            title = meta.get("confirm_title") or "確認"
            template = meta.get("confirm_message") or "この処理を実行してもよろしいですか？"
            raw_data_id = inputs.get("dropdown:devaluation_raw_data_selection")
            file_path = inputs.get("dropdown:write_data")
            message = template.format(
                raw_data_id=raw_data_id if raw_data_id is not None else "",
                file_path=file_path if file_path is not None else "",
            )

            buttons_mode = (meta.get("confirm_buttons") or "ok_cancel")

            msg_box = QMessageBox(self)
            msg_box.setIcon(QMessageBox.Warning)
            msg_box.setWindowTitle(title)
            msg_box.setText(message)

            if str(buttons_mode).lower() in {"yes_no", "yesno"}:
                msg_box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
                try:
                    msg_box.button(QMessageBox.Yes).setText("Yes")
                    msg_box.button(QMessageBox.No).setText("No")
                except Exception:
                    pass
                msg_box.setDefaultButton(QMessageBox.No)
                result = msg_box.exec_()
                if result != QMessageBox.Yes:
                    self.parent_window.log_viewer.append_info("ユーザーによりキャンセルされました")
                    return
            else:
                msg_box.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
                msg_box.setDefaultButton(QMessageBox.Cancel)
                result = msg_box.exec_()
                if result != QMessageBox.Ok:
                    self.parent_window.log_viewer.append_info("ユーザーによりキャンセルされました")
                    return
        
        if not inputs:
            self.parent_window.log_viewer.append_error("警告: 入力がありません")
        
        # 実行元タブを親ウィンドウに記録（プロセス終了後のdropdown更新用）
        try:
            self.parent_window._invoking_tab_content = self
        except Exception:
            pass

        # 親ウィンドウのプロセス実行メソッドを呼び出し（辞書形式で渡す）
        self.parent_window.execute_process(script_path, inputs, info)


# ----------------------------- メイン画面 -----------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()

        # ★★★ プロセス実行時刻管理用 ★★★
        self.process_start_time = None  # 追加

        # ★★★ プロセス実行状態管理 ★★★
        # running_processes は {process_id(int): QProcess} を保持する。
        # process_id は process_counter から生成される内部用IDであり、
        # UI 側では button_id（スクリプトパス）を一意な識別子として扱い、
        # 必要に応じて両者を対応付けてプロセスを管理する。
        self.running_processes = {}
        self.process_counter = 0 # running_processes 用の一意な process_id を発行するカウンター（button_id とは別）

        # ボタンとメタ情報をペアで管理
        self.all_process_buttons = []  # [(btn, meta), (btn, meta), ...]

        # ★★★ 状態インジケーター用タイマー ★★★
        self.blink_timer = None
        self.blink_state = False  # 点滅用の状態フラグ

        # ★★★ パッケージチェックを最初に実行 ★★★
        all_installed, missing_packages, import_errors = check_required_packages()
        
        if not all_installed:
            # ログビューアーがまだないので、後で表示
            self._missing_packages = missing_packages
            self._import_errors = import_errors
        else:
            self._missing_packages = None
            self._import_errors = None

        # アイコンを設定
        self._set_window_icon()

        # トップディレクトリの meta.json からタイトルとバージョンを読み込み
        app_meta = self._load_app_meta()
        app_title = app_meta.get("app_title", "アプリケーション")
        app_version = app_meta.get("app_version", "")
        app_description = app_meta.get("description", "")
        
        # ウィンドウタイトルにバージョンを含める
        if app_version:
            self.setWindowTitle(f"{app_title} v{app_version}")
        else:
            self.setWindowTitle(app_title)

        self.setGeometry(100, 100, 1200, 800)

        self.tab_manager = TabManager(BASE_SCRIPTS_DIR)

        # TabContent を (category_num, tab_num) で引けるように保持（タブ間同期などで使用）
        self._tab_contents: dict[tuple[int, int], TabContent] = {}

        # メインスプリッター（上下分割）
        main_splitter = QSplitter(Qt.Vertical)
        self.setCentralWidget(main_splitter)

        # 上部コンテナ（ボタン + カテゴリタブ）
        top_container = QWidget()
        top_layout = QVBoxLayout(top_container)
        top_layout.setContentsMargins(5, 5, 5, 0)
        top_layout.setSpacing(5)
        
        # UI更新ボタンを含むヘッダー部分
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.addStretch()
    
        # ★★★ 状態インジケーターを追加 ★★★
        self.status_indicator = QLabel("● スタンバイ")
        self.status_indicator.setStyleSheet("""
            QLabel {
                background-color: #e8f5e9;
                color: #2e7d32;
                border: 2px solid #4caf50;
                border-radius: 6px;
                padding: 6px 16px;
                font-weight: bold;
                font-size: 13px;
            }
        """)
        self.status_indicator.setMinimumWidth(150)
        self.status_indicator.setAlignment(Qt.AlignCenter)
        header_layout.addWidget(self.status_indicator)
        
        # スペーサー
        header_layout.addSpacing(10)
        
        refresh_btn = QPushButton("🔄 UI更新")
        refresh_btn.setMaximumWidth(120)
        refresh_btn.setStyleSheet("""
            QPushButton {
                background-color: #0078d4;
                color: white;
                border: none;
                padding: 6px 12px;
                font-weight: bold;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #106ebe;
            }
            QPushButton:pressed {
                background-color: #005a9e;
            }
        """)
        refresh_btn.clicked.connect(self.refresh_ui)
        
        header_layout.addWidget(refresh_btn)
        top_layout.addLayout(header_layout)
                
        # ★★★ 1段目: カテゴリタブ（緑色・パディング拡大）★★★
        self.category_tab_widget = QTabWidget()
        self.category_tab_widget.setMinimumHeight(400)
        self.category_tab_widget.setObjectName("CategoryTabWidget")
        
        # ★★★ カテゴリタブのみに緑色を付けるスタイル（パディング拡大版）★★★
        self.category_tab_widget.setStyleSheet("""
            /* カテゴリタブ（1段目）のスタイル */
            #CategoryTabWidget::pane {
                border: 2px solid #43a047;
                border-radius: 4px;
                background-color: white;
                margin-top: 0px;
            }
            
            #CategoryTabWidget > QTabBar::tab {
                background-color: #c8e6c9;
                color: #1b5e20;
                border: 2px solid #81c784;
                border-bottom: none;
                border-top-left-radius: 4px;
                border-top-right-radius: 4px;
                padding: 10px 20px;
                margin-right: 2px;
                margin-bottom: 0px;
                margin-top: 0px;
                min-height: 24px;
                min-width: 40px;
                font-weight: bold;
            }
            
            #CategoryTabWidget > QTabBar::tab:selected {
                background-color: #43a047;
                color: white;
                border-color: #43a047;
                margin-top: 0px;
                margin-bottom: 0px;
            }
            
            #CategoryTabWidget > QTabBar::tab:hover {
                background-color: #a5d6a7;
            }
            
            #CategoryTabWidget > QTabBar::tab:!selected {
                margin-top: 0px;
                margin-bottom: 0px;
            }
            
            #CategoryTabWidget > QTabBar {
                alignment: left;
            }
        """)
        
        top_layout.addWidget(self.category_tab_widget)
        
        main_splitter.addWidget(top_container)

        # 下部: ログ表示エリア（変更なし）
        log_container = QWidget()
        log_layout = QVBoxLayout(log_container)
        log_layout.setContentsMargins(5, 5, 5, 5)
        
        log_header = QHBoxLayout()
        log_label = QLabel("実行ログ")
        log_label.setStyleSheet("font-weight: bold; font-size: 12px;")
        log_header.addWidget(log_label)
        
        clear_log_btn = QPushButton("ログクリア")
        clear_log_btn.setMaximumWidth(100)
        clear_log_btn.clicked.connect(self.clear_log)
        log_header.addWidget(clear_log_btn)
        log_header.addStretch()
        
        log_layout.addLayout(log_header)
        
        self.log_viewer = LogViewer()
        log_layout.addWidget(self.log_viewer)
        
        log_container.setMinimumHeight(200)
        main_splitter.addWidget(log_container)
        
        # スプリッターの初期サイズを設定
        main_splitter.setSizes([400, 400])
        main_splitter.setStretchFactor(0, 1)
        main_splitter.setStretchFactor(1, 1)

        # 初回描画
        self.rescan_and_rebuild()
        
        self.log_viewer.append_info("=== アプリケーション起動 ===")
        if app_version:
            self.log_viewer.append_info(f"バージョン: {app_version}")
        if app_description:
            self.log_viewer.append_log(f"説明: {app_description}")

        # ★★★ パッケージチェック結果をログに出力 ★★★
        if self._missing_packages:
            self.log_viewer.append_error("\n=== パッケージチェック: 不足あり ===")
            for pkg in self._missing_packages:
                self.log_viewer.append_error(f"  ✗ {pkg}")
            self.log_viewer.append_info(f"\nインストールコマンド:")
            self.log_viewer.append_log(f"  pip install {' '.join(self._missing_packages)}")
            
            # ダイアログで警告表示
            show_package_check_dialog(self, self._missing_packages, self._import_errors)
        else:
            self.log_viewer.append_success("\n=== パッケージチェック: OK ===")
            self.log_viewer.append_success("  ✓ 必要なパッケージがすべて揃っています")
        
        # 環境検証
        self._verify_execution_environment()

    def _set_window_icon(self):
        """ウィンドウアイコンを設定"""
        
        # アイコンファイルのパスを取得
        if getattr(sys, 'frozen', False):
            # EXE環境
            icon_path = Path(sys.executable).parent / "icon.ico"
        else:
            # 開発環境
            icon_path = Path(__file__).parent / "icon.ico"
        
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
            print(f"[INFO] アイコン設定: {icon_path}")
        else:
            print(f"[WARNING] アイコンが見つかりません: {icon_path}")

    def _verify_execution_environment(self):
        """実行環境を検証してログに出力"""
        self.log_viewer.append_info("=== 実行環境の検証 ===")
        
        env_info = ProcessExecutor.verify_environment()
        
        self.log_viewer.append_log(f"実行モード: {'EXE (スタンドアロン)' if env_info['is_frozen'] else '開発環境'}")
        self.log_viewer.append_log(f"アプリディレクトリ: {env_info['app_dir']}")
        
        if env_info['python_executable']:
            self.log_viewer.append_success(f"Python実行ファイル: {env_info['python_executable']}")
        
        if env_info['is_frozen']:
            if env_info['embedded_python_exists']:
                self.log_viewer.append_success("✓ 埋め込みPython: 正常")
            else:
                self.log_viewer.append_error("✗ 埋め込みPython: 見つかりません")
        
        if env_info['errors']:
            self.log_viewer.append_error("環境エラー:")
            for error in env_info['errors']:
                self.log_viewer.append_error(f"  - {error}")
            
            # エラーがある場合は警告ダイアログを表示
            QMessageBox.warning(
                self,
                "環境エラー",
                "実行環境に問題があります。\n"
                "ログエリアを確認してください。\n\n"
                + "\n".join(env_info['errors'])
            )
        
        self.log_viewer.append_info("=== 検証完了 ===\n")

    def refresh_ui(self):
        """UIの情報を再読み込みして更新"""
        self.log_viewer.append_info("\n--- UI更新を開始します ---")
        
        try:
            # 現在選択されているカテゴリとタブのインデックスを保持
            current_category_index = self.category_tab_widget.currentIndex()
            current_tab_index = -1
            
            if current_category_index >= 0:
                current_inner_tab = self.category_tab_widget.currentWidget()
                if isinstance(current_inner_tab, QTabWidget):
                    current_tab_index = current_inner_tab.currentIndex()
            
            # タブを再構築
            self.rescan_and_rebuild()
            
            # 可能であれば同じタブを選択状態に戻す
            if 0 <= current_category_index < self.category_tab_widget.count():
                self.category_tab_widget.setCurrentIndex(current_category_index)
                
                if current_tab_index >= 0:
                    inner_tab = self.category_tab_widget.currentWidget()
                    if isinstance(inner_tab, QTabWidget) and 0 <= current_tab_index < inner_tab.count():
                        inner_tab.setCurrentIndex(current_tab_index)
            
            self.log_viewer.append_success("✓ UI更新が完了しました")
            
        except Exception as e:
            self.log_viewer.append_error(f"UI更新中にエラーが発生しました: {e}")
            import traceback
            traceback.print_exc()

    def _load_app_meta(self):
        """トップディレクトリの meta.json を読み込む"""
        meta_path = os.path.join(os.path.dirname(__file__), "meta.json")
        if os.path.isfile(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                print(f"警告: meta.json の読み込みに失敗しました: {e}", file=sys.stderr)
        return {}

    def clear_log(self):
        """ログをクリア"""
        self.log_viewer.clear_log()

    def rescan_and_rebuild(self):
        """カテゴリとタブの再構築"""
        # ★★★ ボタンリストをクリア ★★★
        self.all_process_buttons.clear()

        # TabContent インデックスを再構築
        self._tab_contents.clear()
    
        self.tab_manager.scan()
        
        # 既存のカテゴリタブをクリア
        self.category_tab_widget.clear()
        
        # ★★★ 既存の接続を解除（重複防止）★★★
        try:
            self.category_tab_widget.currentChanged.disconnect()
        except:
            pass
        
        if not self.tab_manager.categories:
            empty_widget = QWidget()
            empty_layout = QVBoxLayout(empty_widget)
            empty_layout.addWidget(QLabel(
                "category* ディレクトリが見つかりません。\n"
                "workflows/category1/tab1 等を作成してください。"
            ))
            empty_layout.addStretch()
            self.category_tab_widget.addTab(empty_widget, "情報")
            return
        
        # カテゴリごとにタブウィジェットを構築
        for cat_num, cat_info in self.tab_manager.categories.items():
            cat_meta = cat_info.get("meta", {})
            cat_label = cat_meta.get("category_label", f"カテゴリ{cat_num}")
            
            # ★★★ 2段目: このカテゴリ内のタブウィジェット（オレンジ系スタイル）★★★
            inner_tab_widget = QTabWidget()
            inner_tab_widget.setObjectName(f"InnerTabWidget_{cat_num}")
            
            # ここでゲタ付きの TabBar をセット
            inner_tab_widget.setTabBar(AutoWidthTabBar(extra_width=40))
            
            # ★★★ 内部タブの省略を無効化（追加）★★★
            inner_tab_widget.tabBar().setElideMode(Qt.ElideNone)
            inner_tab_widget.tabBar().setUsesScrollButtons(True)
            inner_tab_widget.tabBar().setExpanding(False)
            
            # ★★★ タブ幅を文字数に応じて調整（ゲタを履かせる）★★★
            # ★★★ 内部タブにオレンジ系のスタイルを適用 ★★★
            inner_tab_widget.setStyleSheet(f"""
                /* 内部タブ（2段目）のスタイル - オレンジ系 */
                #InnerTabWidget_{cat_num}::pane {{
                    border: 2px solid #f57c00;
                    border-radius: 4px;
                    background-color: white;
                    margin-top: 0px;
                }}
                
                #InnerTabWidget_{cat_num} > QTabBar::tab {{
                    background-color: #ffe0b2;
                    color: #e65100;
                    border: 2px solid #ffb74d;
                    border-bottom: none;
                    border-top-left-radius: 4px;
                    border-top-right-radius: 4px;
                    padding: 6px 10px;
                    margin-right: 4px;
                    margin-bottom: 0px;
                    margin-top: 0px;
                    min-height: 28px;
                    font-weight: bold;
                }}
                
                #InnerTabWidget_{cat_num} > QTabBar::tab:selected {{
                    background-color: #ff9800;
                    color: white;
                    border-color: #f57c00;
                    margin-top: 0px;
                    margin-bottom: 0px;
                    padding: 6px 10px;
                }}
                
                #InnerTabWidget_{cat_num} > QTabBar::tab:hover {{
                    background-color: #ffcc80;
                }}
                
                #InnerTabWidget_{cat_num} > QTabBar::tab:!selected {{
                    margin-top: 0px;
                    margin-bottom: 0px;
                }}
                
                #InnerTabWidget_{cat_num} > QTabBar {{
                    alignment: left;
                }}
            """)
                                                
            tabs = cat_info.get("tabs", {})
            if not tabs:
                empty_widget = QWidget()
                empty_layout = QVBoxLayout(empty_widget)
                empty_layout.addWidget(QLabel(f"{cat_label} 内に tab* がありません。"))
                empty_layout.addStretch()
                inner_tab_widget.addTab(empty_widget, "情報")
            else:
                for tab_num, tab_info in tabs.items():
                    tab_meta = tab_info.get("meta", {})
                    tab_label = tab_meta.get("tab_label", f"タブ{tab_num}")

                    # タブコンテンツを作成
                    tab_content = TabContent(tab_info, self)

                    # タブ間同期用: (category_num, tab_num) -> TabContent
                    try:
                        self._tab_contents[(int(cat_num), int(tab_num))] = tab_content
                    except Exception:
                        pass

                    inner_tab_widget.addTab(tab_content, tab_label)

                # タブ切り替え時のイベントに接続
                inner_tab_widget.currentChanged.connect(
                    lambda index, widget=inner_tab_widget: self._on_inner_tab_changed(widget, index)
                )

                # 初回表示時にも dropdown を更新
                first_widget = inner_tab_widget.widget(0)
                if first_widget and isinstance(first_widget, TabContent):
                    QTimer.singleShot(100, first_widget.reload_dropdowns)

            # カテゴリタブに追加
            self.category_tab_widget.addTab(inner_tab_widget, cat_label)
        
        # ★★★ カテゴリ切り替え時のイベントに接続（新規追加）★★★
        self.category_tab_widget.currentChanged.connect(self._on_category_changed)

        # meta.json 定義に基づく「同一カテゴリ内 dropdown 同期」をセットアップ
        self._setup_dropdown_sync_from_meta()


    def _find_dropdown_by_name(self, tab_content: "TabContent", *, name: str) -> Optional["DropdownInputArea"]:
        """TabContent 内から name で dropdown を探す（input番号に依存しない）。

        Parameters
        ----------
        tab_content : TabContent
            対象となるタブのコンテンツオブジェクト。`input_metadata` および
            `dropdown_inputs` を参照して検索を行う。
        name : str
            検索対象の dropdown に設定されている論理名（`name` メタデータ）。

        Returns
        -------
        Optional[DropdownInputArea]
            該当する dropdown が見つかった場合はその `DropdownInputArea` を返す。
            見つからない場合やエラーが発生した場合は `None` を返す。
        """

        try:
            for num, meta in (tab_content.input_metadata or {}).items():
                if meta.get("type") == "dropdown" and meta.get("name") == name:
                    return (tab_content.dropdown_inputs or {}).get(num)
        except Exception:
            return None
        return None


    def _iter_dropdown_sync_specs(self, tab_content: "TabContent") -> list[dict]:
        """tab_meta の dropdown 同期設定を正規化して返す。

        tab_meta.json の例:
            {
              "tab_label": "Sim1",
              "dropdown_sync": [
                {"group": "year_quarter", "role": "source", "names": ["fiscal_year_selection", "quarter_selection"]}
              ]
            }

        - group: 同期グループ名（同一カテゴリ内で同じ group を持つタブ同士を同期）
        - role: "source" / "target"
        - names: 同期する dropdown の input.name 配列
        """

        try:
            tab_info = getattr(tab_content, "tab_info", None) or {}
            tab_meta = tab_info.get("meta", {}) or {}
        except Exception:
            return []

        raw = tab_meta.get("dropdown_sync")
        if raw is None:
            raw = tab_meta.get("sync_dropdowns")

        if raw is None:
            return []
        if isinstance(raw, dict):
            return [raw]
        if isinstance(raw, list):
            return [s for s in raw if isinstance(s, dict)]
        return []


    def _setup_dropdown_sync_from_meta(self) -> None:
        """meta.json の定義に従い、同一カテゴリ内の dropdown 同期をセットアップする。"""

        groups: dict[tuple[int, str], dict] = {}

        for (cat_num, tab_num), tab_content in (self._tab_contents or {}).items():
            specs = self._iter_dropdown_sync_specs(tab_content)
            if not specs:
                continue

            for spec in specs:
                group = str(spec.get("group") or spec.get("sync_group") or "").strip()
                if not group:
                    continue

                role = str(spec.get("role") or ("source" if spec.get("source") else "target")).strip().lower()
                if role not in {"source", "target"}:
                    role = "target"

                names_raw = spec.get("names")
                if names_raw is None:
                    names_raw = spec.get("dropdown_names")

                if isinstance(names_raw, str):
                    names = [names_raw]
                elif isinstance(names_raw, list):
                    names = names_raw
                else:
                    names = []

                names = [str(n).strip() for n in names if str(n).strip()]

                key = (int(cat_num), group)
                g = groups.setdefault(key, {"sources": [], "targets": [], "names_by_tab": {}})

                tab_key = (int(cat_num), int(tab_num))
                if role == "source":
                    g["sources"].append((tab_key, tab_content))
                else:
                    g["targets"].append((tab_key, tab_content))

                if names:
                    g["names_by_tab"][tab_key] = names

        for (_cat_num, _group), g in groups.items():
            sources = list(g.get("sources") or [])
            targets = list(g.get("targets") or [])
            if not sources or not targets:
                continue

            src_tab_key, src = sources[0]

            names = list((g.get("names_by_tab") or {}).get(src_tab_key) or [])
            if not names:
                # fallback: union of names defined on any tab in the group
                union: set[str] = set()
                for ns in (g.get("names_by_tab") or {}).values():
                    try:
                        union.update([str(x).strip() for x in (ns or []) if str(x).strip()])
                    except Exception:
                        continue
                names = sorted(union)

            if not names:
                continue

            dst_tabs = [tc for (tk, tc) in targets if tk != src_tab_key]
            if not dst_tabs:
                continue

            self._wire_dropdown_sync(src, dst_tabs, names)


    def _wire_dropdown_sync(self, src: "TabContent", dst_tabs: list["TabContent"], names: list[str]) -> None:
        """src の dropdown 値を dst_tabs に同期する（names は input.name）。"""

        src_dds: list[tuple[str, DropdownInputArea]] = []
        for n in names:
            dd = self._find_dropdown_by_name(src, name=str(n))
            if dd is not None:
                src_dds.append((str(n), dd))

        if not src_dds:
            return

        def _sync(_idx: Optional[int] = None) -> None:
            _ = _idx
            for name, src_dd in src_dds:
                try:
                    value = src_dd.get_value()
                except Exception:
                    value = ""
                if not str(value or "").strip():
                    continue

                for dst in dst_tabs:
                    dd = self._find_dropdown_by_name(dst, name=name)
                    if dd is None:
                        continue
                    try:
                        dd.combo_box.blockSignals(True)
                    except Exception:
                        pass
                    try:
                        dd.set_value(str(value))
                    finally:
                        try:
                            dd.combo_box.blockSignals(False)
                        except Exception:
                            pass

        # 値変更時に同期
        for _name, dd in src_dds:
            try:
                dd.combo_box.currentIndexChanged.connect(_sync)
            except Exception:
                pass

        # 初期表示時にも同期（options ロードタイミングを考慮して二段で実行）
        try:
            QTimer.singleShot(0, _sync)
            QTimer.singleShot(200, _sync)
        except Exception:
            pass
    
    def _on_category_changed(self, index):
        """カテゴリタブ切り替え時のハンドラ（dropdown再読み込み）"""
        if index < 0:
            return
        
        # 現在選択されているカテゴリ内の内部タブウィジェットを取得
        inner_tab_widget = self.category_tab_widget.widget(index)
        
        if not isinstance(inner_tab_widget, QTabWidget):
            return
        
        # 現在選択されている内部タブのコンテンツを取得
        current_index = inner_tab_widget.currentIndex()
        if current_index < 0:
            return
        
        current_tab_content = inner_tab_widget.widget(current_index)
        
        if current_tab_content and isinstance(current_tab_content, TabContent):
            # dropdownを更新
            self.log_viewer.append_info(f"カテゴリ切り替え: dropdown更新")
            current_tab_content.reload_dropdowns()
    

    def _on_inner_tab_changed(self, tab_widget, index):
        """内部タブ切り替え時のハンドラ（dropdown 再読み込み）"""
        widget = tab_widget.widget(index)
        if widget and isinstance(widget, TabContent):
            widget.reload_dropdowns()

    def _update_running_status(self):
        """実行中プロセス数に応じて状態インジケーターを更新"""
        running_count = len(self.running_processes)
        
        if running_count == 0:
            # スタンバイ状態
            self._stop_status_blink()
            self.status_indicator.setText("● スタンバイ")
            self.status_indicator.setStyleSheet("""
                QLabel {
                    background-color: #e8f5e9;
                    color: #2e7d32;
                    border: 2px solid #4caf50;
                    border-radius: 6px;
                    padding: 6px 16px;
                    font-weight: bold;
                    font-size: 13px;
                }
            """)
        elif running_count == 1:
            # 1つ実行中
            self._start_status_blink()
            self.status_indicator.setText("● 実行中 (1)")
        else:
            # 複数実行中
            self._start_status_blink()
            self.status_indicator.setText(f"● 実行中 ({running_count})")

    def _start_status_blink(self):
        """実行中インジケーターの点滅を開始"""
        
        # 既存のタイマーがあれば停止
        if self.blink_timer:
            self.blink_timer.stop()
        
        # 点滅用タイマーを作成（500ms間隔）
        self.blink_timer = QTimer(self)
        self.blink_timer.timeout.connect(self._toggle_blink_state)
        self.blink_state = True
        self.blink_timer.start(500)  # 500msごとに点滅
        
        # 初期表示
        self._toggle_blink_state()
    
    def _stop_status_blink(self):
        """実行中インジケーターの点滅を停止"""
        if self.blink_timer:
            self.blink_timer.stop()
            self.blink_timer = None
        self.blink_state = False
    
    def _toggle_blink_state(self):
        """点滅状態を切り替え"""
        self.blink_state = not self.blink_state
        
        if self.blink_state:
            # 明るい赤
            self.status_indicator.setText("● 実行中")
            self.status_indicator.setStyleSheet("""
                QLabel {
                    background-color: #ffebee;
                    color: #c62828;
                    border: 2px solid #ef5350;
                    border-radius: 6px;
                    padding: 6px 16px;
                    font-weight: bold;
                    font-size: 13px;
                }
            """)
        else:
            # 暗い赤
            self.status_indicator.setText("● 実行中")
            self.status_indicator.setStyleSheet("""
                QLabel {
                    background-color: #ffcdd2;
                    color: #b71c1c;
                    border: 2px solid #e53935;
                    border-radius: 6px;
                    padding: 6px 16px;
                    font-weight: bold;
                    font-size: 13px;
                }
            """)
    
    def execute_process(self, script_path, inputs, info):
        """プロセスを実行"""
        meta = info.get("meta") or {}
        btn_label = meta.get("button_label", "プログラム")
        allow_multiple = meta.get("allow_multiple_execution", False)
        
        # ★★★ script_pathを一意なIDとして使用 ★★★
        button_id = script_path
        
        # ★★★ 同時実行チェック ★★★
        if not allow_multiple and len(self.running_processes) > 0:
            self.log_viewer.append_error("警告: 既に他のプロセスが実行中です")
            QMessageBox.warning(
                self, 
                "実行中",
                "既に他のプロセスが実行中です。\n完了するまでお待ちください。"
            )
            return
        
        # ★★★ プロセスID生成 ★★★
        self.process_counter += 1
        process_id = self.process_counter
        
        # 実行開始時刻を記録
        from datetime import datetime
        start_time = datetime.now()
        start_time_str = start_time.strftime("%Y-%m-%d %H:%M:%S")
    
        # プロセス実行開始ログ
        self.log_viewer.append_info(f"\n{'='*60}")
        self.log_viewer.append_info(f"[{btn_label}] 実行開始 (ID: {process_id})")
        self.log_viewer.append_success(f"開始時刻: {start_time_str}")
        self.log_viewer.append_info(f"スクリプト: {script_path}")
        self.log_viewer.append_log(f"入力数: {len(inputs)}")
        
        for key, value in inputs.items():
            if isinstance(value, list):
                self.log_viewer.append_log(f"  [{key}] {len(value)} files")
                for f in value:
                    self.log_viewer.append_log(f"    - {f}")
            else:
                self.log_viewer.append_log(f"  [{key}] {value}")
        
        if ProcessExecutor.is_frozen():
            self.log_viewer.append_info("実行環境: EXE (スタンドアロン)")
        else:
            self.log_viewer.append_info("実行環境: 開発モード")
        
        self.log_viewer.append_info(f"{'='*60}\n")
    
        # ★★★ 修正: _find_button_by_id() を使用 ★★★
        executing_button = self._find_button_by_id(button_id)
        
        # 全ボタンを無効化
        self._set_all_process_buttons_enabled(False)
        
        # allow_multiple_execution=true の場合のみ、該当ボタンを再有効化
        if allow_multiple and executing_button:
            executing_button.setEnabled(True)
            self.log_viewer.append_info(f"→ [{btn_label}] のみ複数実行可能（他ボタンは無効）")
        else:
            self.log_viewer.append_info("→ 全てのプロセスボタンを無効化しました")
    
        # ★★★ QProcess作成と管理 ★★★
        process = QProcess(self)

        # 実行元タブ（TabContent）を取得してプロセスに紐づける
        tab_content = getattr(self, "_invoking_tab_content", None)
        try:
            self._invoking_tab_content = None
        except Exception:
            pass
        
        # プロセス情報を保存（終了時に使用）
        process.process_id = process_id
        process.start_time = start_time
        process.btn_label = btn_label
        process.allow_multiple = allow_multiple
        process.button_id = button_id  # ★ IDを保存
        process.tab_content = tab_content  # 実行元タブ（dropdown更新用）
            
        # シグナル接続
        process.readyReadStandardOutput.connect(
            lambda p=process: self._handle_stdout(p)
        )
        process.readyReadStandardError.connect(
            lambda p=process: self._handle_stderr(p)
        )
        process.finished.connect(
            lambda exit_code, exit_status, p=process: 
                self._process_finished(exit_code, exit_status, p)
        )
        
        # 入力辞書をJSON文字列に変換
        import json
        inputs_json = json.dumps(inputs, ensure_ascii=False)
        
        # プロセス開始
        try:
            ProcessExecutor.start_process(process, script_path, [inputs_json])
            self.running_processes[process_id] = process
            self.log_viewer.append_success(f"プロセス (ID: {process_id}) を起動しました")
            
            # ★★★ 状態インジケーター更新 ★★★
            self._update_running_status()
            
        except FileNotFoundError as e:
            self.log_viewer.append_error(f"エラー: {e}")
            QMessageBox.critical(
                self, 
                "Python実行環境エラー", 
                f"{e}\n\npython_embeddedフォルダが正しく配置されているか確認してください。"
            )
            # エラー時の復旧
            self._set_all_process_buttons_enabled(True)
            self._update_running_status()
            
        except RuntimeError as e:
            self.log_viewer.append_error(f"プロセス起動エラー: {e}")
            QMessageBox.critical(self, "エラー", str(e))
            self._set_all_process_buttons_enabled(True)
            self._update_running_status()
    
    def _find_button_by_id(self, button_id):
        """
        ボタンIDから対応するボタンを検索
        
        Args:
            button_id (str): ボタンの一意な識別子（通常はスクリプトパス）
        
        Returns:
            QPushButton or None: 見つかったボタン、なければNone
        """
        for btn, meta in self.all_process_buttons:
            try:
                if meta.get("button_id") == button_id:
                    return btn
            except RuntimeError:
                # ボタンが既に削除されている場合
                continue
        return None
        
    def _set_all_process_buttons_enabled(self, enabled: bool):
        """
        全プロセスボタンの有効/無効を切り替え
        ★★★ 単純に全ボタンをenabled状態にする（個別制御は呼び出し元で実施）★★★
        """
        for btn, meta in self.all_process_buttons:
            try:
                btn.setEnabled(enabled)
            except RuntimeError:
                # ボタンが既に削除されている場合を考慮
                pass

    def _handle_stdout(self, process):
        """標準出力を処理（エンコーディング対応強化版）"""
        if not process:
            return
        
        try:
            data = process.readAllStandardOutput()
            if not data or data.isEmpty():
                return
            
            # ★★★ 複数のエンコーディングで試行 ★★★
            text = None
            for encoding in ['utf-8', 'cp932', 'shift-jis', 'latin-1']:
                try:
                    text = bytes(data).decode(encoding, errors='strict').strip()
                    break
                except UnicodeDecodeError:
                    continue
            
            # すべて失敗した場合はreplaceで強制デコード
            if text is None:
                text = bytes(data).decode('utf-8', errors='replace').strip()
            
            if not text:
                return
            
            process_id = getattr(process, 'process_id', '?')
            
            for line in text.split('\n'):
                if not line.strip():
                    continue
                
                prefix = f"[ID:{process_id}] "
                
                if "エラー" in line or "ERROR" in line or "失敗" in line or "error" in line.lower():
                    self.log_viewer.append_error(prefix + line)
                elif "完了" in line or "成功" in line or "SUCCESS" in line or "success" in line.lower():
                    self.log_viewer.append_success(prefix + line)
                elif line.startswith("===") or "開始" in line or "start" in line.lower():
                    self.log_viewer.append_info(prefix + line)
                else:
                    self.log_viewer.append_log(prefix + line)
        
        except Exception as e:
            print(f"[WARNING] stdout処理中のエラー: {e}", file=sys.stderr)
    
    
    def _handle_stderr(self, process):
        """標準エラー出力を処理（エンコーディング対応強化版）"""
        if not process:
            return
        
        try:
            data = process.readAllStandardError()
            if not data or data.isEmpty():
                return
            
            # ★★★ 複数のエンコーディングで試行 ★★★
            text = None
            for encoding in ['utf-8', 'cp932', 'shift-jis', 'latin-1']:
                try:
                    text = bytes(data).decode(encoding, errors='strict').strip()
                    break
                except UnicodeDecodeError:
                    continue
            
            if text is None:
                text = bytes(data).decode('utf-8', errors='replace').strip()
            
            if not text:
                return
            
            process_id = getattr(process, 'process_id', '?')
            
            for line in text.split('\n'):
                if not line.strip():
                    continue
                self.log_viewer.append_error(f"[ID:{process_id}][ERROR] {line}")
        
        except Exception as e:
            print(f"[WARNING] stderr処理中のエラー: {e}", file=sys.stderr)
        
    def _process_finished(self, exit_code, exit_status, process):
        """プロセス終了時の処理"""
        try:
            process_id = getattr(process, 'process_id', '?')
            start_time = getattr(process, 'start_time', None)
            btn_label = getattr(process, 'btn_label', 'プログラム')
            allow_multiple = getattr(process, 'allow_multiple', False)
            button_id = getattr(process, 'button_id', None)  # ★ IDを取得
            tab_content = getattr(process, 'tab_content', None)

            # 終了時刻と経過時間を計算
            from datetime import datetime
            end_time = datetime.now()
            end_time_str = end_time.strftime("%Y-%m-%d %H:%M:%S")
            
            if start_time:
                elapsed = end_time - start_time
                elapsed_seconds = elapsed.total_seconds()
                
                hours = int(elapsed_seconds // 3600)
                minutes = int((elapsed_seconds % 3600) // 60)
                seconds = elapsed_seconds % 60
                
                if hours > 0:
                    elapsed_str = f"{hours}時間{minutes}分{seconds:.2f}秒"
                elif minutes > 0:
                    elapsed_str = f"{minutes}分{seconds:.2f}秒"
                else:
                    elapsed_str = f"{seconds:.2f}秒"
                
                start_time_str = start_time.strftime("%Y-%m-%d %H:%M:%S")
            else:
                elapsed_str = "不明"
                start_time_str = "不明"
            
            # ログ出力
            self.log_viewer.append_info(f"\n{'='*60}")
            
            if exit_code == 0:
                self.log_viewer.append_success(
                    f"[{btn_label}] 正常終了 (ID: {process_id}, 終了コード: {exit_code})"
                )
            else:
                self.log_viewer.append_error(
                    f"[{btn_label}] 異常終了 (ID: {process_id}, 終了コード: {exit_code})"
                )
            
            self.log_viewer.append_info(f"開始時刻: {start_time_str}")
            self.log_viewer.append_info(f"終了時刻: {end_time_str}")
            self.log_viewer.append_success(f"経過時間: {elapsed_str}")
            
            # ★★★ プロセスリストから削除 ★★★
            if process_id in self.running_processes:
                del self.running_processes[process_id]
            
            # ★★★ 全プロセス終了時のみボタン再有効化 ★★★
            if len(self.running_processes) == 0:
                self._set_all_process_buttons_enabled(True)
                self.log_viewer.append_info("→ すべてのプロセスが終了しました")
            else:
                # ★★★ まだ実行中のプロセスがある場合 ★★★
                self._set_all_process_buttons_enabled(False)
                
                # 実行中のプロセスで allow_multiple=true のボタンを有効化
                for proc in self.running_processes.values():
                    if getattr(proc, 'allow_multiple', False):
                        proc_button_id = getattr(proc, 'button_id', None)
                        if proc_button_id:
                            btn = self._find_button_by_id(proc_button_id)
                            if btn:
                                btn.setEnabled(True)
                
                self.log_viewer.append_info(
                    f"→ 残り {len(self.running_processes)} 個のプロセスが実行中"
                )

            # ★★★ 状態インジケーター更新 ★★★
            self._update_running_status()
            
            self.log_viewer.append_info(f"{'='*60}\n")

            # 正常終了時は、実行元タブの dropdown をリロードしてDB由来の選択肢を更新
            if exit_code == 0 and tab_content is not None:
                try:
                    if hasattr(tab_content, "reload_dropdowns"):
                        tab_content.reload_dropdowns()
                except Exception as e:
                    # UI側の更新失敗は致命ではないため、ログだけ出して続行
                    try:
                        self.log_viewer.append_error(f"dropdown更新エラー: {e}")
                    except Exception:
                        pass
            
            # ダイアログメッセージ
            if not hasattr(sys, '_called_from_test'):
                if exit_code == 0:
                    dialog_message = (
                        f"{btn_label} (ID: {process_id}) を実行しました。\n\n"
                        f"開始時刻: {start_time_str}\n"
                        f"終了時刻: {end_time_str}\n"
                        f"経過時間: {elapsed_str}"
                    )
                    QMessageBox.information(self, "情報", dialog_message)
                else:
                    dialog_message = (
                        f"{btn_label} (ID: {process_id}) の実行中にエラーが発生しました。\n"
                        f"終了コード: {exit_code}\n\n"
                        f"開始時刻: {start_time_str}\n"
                        f"終了時刻: {end_time_str}\n"
                        f"経過時間: {elapsed_str}"
                    )
                    QMessageBox.critical(self, "エラー", dialog_message)
            
        except Exception as e:
            import traceback
            error_message = f"_process_finished error: {e}\n{traceback.format_exc()}"
            try:
                # Prefer logging via log_viewer for consistency with the rest of the app
                self.log_viewer.append_error(error_message)
            except Exception:
                # Fallback: write directly to stderr to avoid losing the error completely
                sys.stderr.write(error_message + "\n")
        finally:
            # プロセスオブジェクトをクリーンアップ
            try:
                process.deleteLater()
            except Exception:
                pass

    def closeEvent(self, event):
        """
        アプリケーション終了時の処理
        """
        # ★★★ DropAreaの設定を保存 ★★★
        try:
            DropArea.save_settings()
        except Exception as e:
            self.log_viewer.append_error(f"設定保存エラー: {e}")
        
        # 既存の終了処理があればここに追加
        event.accept()

                
# ---------------------------- エントリーポイント ----------------------------
if __name__ == "__main__":
    _configure_qt_high_dpi()
    app = QApplication(sys.argv)
    _apply_global_ui_font(app)

    # アプリケーション全体のアイコンを設定
    if getattr(sys, 'frozen', False):
        # EXE環境
        icon_path = Path(sys.executable).parent / "icon.ico"
    else:
        # 開発環境
        icon_path = Path(__file__).parent / "icon.ico"
    
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    w = MainWindow()
    w.show()
    sys.exit(app.exec_())
