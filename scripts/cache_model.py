"""Fetch the open RF-DETR Nano checkpoint before an offline demonstration."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from ylg.detector import VehicleDetector

detector = VehicleDetector(device="cpu").load()
print(detector.metadata())
print("Модель готова. Для первого запуска и загрузки весов нужен интернет.")
