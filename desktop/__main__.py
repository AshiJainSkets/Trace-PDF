"""Run the desktop app from source:  .venv\\Scripts\\python.exe -m desktop [file.pdf]"""
import sys

from desktop.app import main

if __name__ == "__main__":  # required: the PDF worker process re-imports the main module
    sys.exit(main())
