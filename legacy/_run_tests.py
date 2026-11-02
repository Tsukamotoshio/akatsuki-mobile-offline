# -*- coding: utf-8 -*-
"""批量跑 servers/_test_*.py 并汇总（_tmp_tests_out.txt）。

⚠️ 不依赖当前目录：脚本、输出文件和子进程都以本文件所在目录（servers/）为准，
  这样 `python servers/_run_tests.py`（仓库根）和 `python _run_tests.py`
  （servers/）行为一致（#2 Codex review 第 3 条）。
"""
import glob
import io
import os
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
files = sorted(os.path.basename(p)
               for p in glob.glob(os.path.join(HERE, '_test_*.py')))
out = io.open(os.path.join(HERE, '_tmp_tests_out.txt'), 'w', encoding='utf-8')
fails = []
env = dict(os.environ, AKATSUKI_NO_AT_BONUS="1")
# wa148：测试开战不能截断正在运行的服务器的 battle_log.jsonl
env["AKATSUKI_BATTLE_LOG"] = os.path.join(HERE, "_tmp_battle_log_test.jsonl")
for f in files:
    try:
        p = subprocess.run(['uv', 'run', 'python', f], cwd=HERE,
                           capture_output=True,
                           text=True, encoding='utf-8', errors='replace',
                           timeout=300, env=env)
    except subprocess.TimeoutExpired:
        out.write('%-30s TIMEOUT\n' % f)
        fails.append(f)
        continue
    so = p.stdout or ''
    tail = [x for x in so.strip().splitlines() if x.strip()]
    last = tail[-1] if tail else '(no output)'
    ok = p.returncode == 0 and ('ALL OK' in so or '全部 PASS' in so)
    out.write('%-30s rc=%s %s | %s\n'
              % (f, p.returncode, 'OK  ' if ok else 'FAIL', last[:110]))
    if not ok:
        fails.append(f)
        out.write('---- %s stdout tail ----\n%s\n---- stderr tail ----\n%s\n'
                  % (f, so[-3000:], (p.stderr or '')[-2000:]))
out.write('\n%d files, %d FAIL: %s\n' % (len(files), len(fails), fails))
out.close()
print('done: %d files, fails=%s' % (len(files), fails))
