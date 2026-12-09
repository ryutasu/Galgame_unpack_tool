"""PyInstaller 進入點（套件內的 __main__ 用相對匯入，不能直接當進入點）。"""
import multiprocessing
import sys

from galtl.gui.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()  # 預覽解碼用的子行程在打包後需要
    sys.exit(main())
