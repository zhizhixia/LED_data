"""集控室 LED 串口实采直显版入口。"""

import sys


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    from display_live.app import run

    raise SystemExit(run())
