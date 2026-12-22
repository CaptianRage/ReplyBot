# Запуск ReplyBot БЕЗ чёрного окна консоли: двойной клик по этому файлу.
# Логи пишутся в ReplyBot_log.txt рядом (ПКМ по кружку → «📄 Открыть лог»).
import os
import runpy
import sys

here = os.path.dirname(os.path.abspath(__file__))
os.chdir(here)
sys.path.insert(0, here)
main = os.path.join(here, "replybot.py")
sys.argv = [main] + sys.argv[1:]
runpy.run_path(main, run_name="__main__")
