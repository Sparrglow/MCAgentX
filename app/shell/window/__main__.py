"""`python -m shell.window` 的 Python 模块入口（启动.bat 与快捷方式共同目标）。

M6-14.4：快捷方式直连（pythonw -m shell.window，无 env 注入）也经此到达
main.main()——由 main 内的 _bootstrap_env() 统一自举分层形态路径。
"""
import sys


def main() -> int:
    from shell.window.main import main as _main
    return _main()


if __name__ == "__main__":
    sys.exit(main())