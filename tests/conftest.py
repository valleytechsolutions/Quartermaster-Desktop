import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QMDESK_OFFLINE", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import qmdesk  # noqa: E402  puts the engine on the path

assert qmdesk.__version__
