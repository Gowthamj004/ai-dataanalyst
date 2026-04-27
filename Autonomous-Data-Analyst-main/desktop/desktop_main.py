import sys
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication, QMainWindow
from PySide6.QtWebEngineWidgets import QWebEngineView

BACKEND_HOST = "127.0.0.1"
BACKEND_PORT = 8000
BACKEND_URL = f"http://{BACKEND_HOST}:{BACKEND_PORT}/login.html"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AI Data Analyst Pro")
        self.resize(1280, 800)

        self.view = QWebEngineView(self)
        self.setCentralWidget(self.view)

        self.view.load(QUrl(BACKEND_URL))


def start_backend():
    """
    Start FastAPI backend using uvicorn as a subprocess.
    Assumes main.py is at backend/app/main.py and app is 'main:app'.
    """
    # project_root = .../your_project/
    project_root = Path(__file__).resolve().parents[1]
    backend_dir = project_root / "backend" / "app"

    print("BACKEND DIR =", backend_dir)  # helpful to verify correct folder

    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "main:app",
        "--host",
        BACKEND_HOST,
        "--port",
        str(BACKEND_PORT),
    ]

    # Start uvicorn in backend/app directory
    proc = subprocess.Popen(
        cmd,
        cwd=str(backend_dir),
    )
    return proc


def wait_for_backend(timeout: float = 10.0) -> bool:
    """
    Wait up to `timeout` seconds for backend to start listening.
    """
    import socket

    start = time.time()
    while time.time() - start < timeout:
        try:
            with socket.create_connection((BACKEND_HOST, BACKEND_PORT), timeout=1):
                return True
        except OSError:
            time.sleep(0.3)
    return False


def main():
    # 1) Start backend
    proc = start_backend()

    # 2) Wait for backend to be ready
    if not wait_for_backend(timeout=15):
        print("Backend did not start in time.")
        proc.terminate()
        sys.exit(1)

    # 3) Start Qt app
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()

    # 4) Ensure backend stops when GUI exits
    def cleanup():
        if proc.poll() is None:
            proc.terminate()

    app.aboutToQuit.connect(cleanup)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
