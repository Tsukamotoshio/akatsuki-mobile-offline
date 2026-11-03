"""config.py 的测试：首次生成默认配置、改一项生效、写错键名报错。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server import config                                          # noqa: E402


def test_config(tmp_path, monkeypatch):
    p = tmp_path / "config" / "server.json"
    monkeypatch.setattr(config, "DEFAULT_PATH", str(p))
    assert config.load(str(p)) == config.DEFAULTS and json.loads(p.read_text(encoding="utf-8")) == config.DEFAULTS
    p.write_text('﻿{"port": 23000}', encoding="utf-8")       # 带 BOM
    assert config.load(str(p)) == {**config.DEFAULTS, "port": 23000}
    p.write_text('{"prot": 23000}', encoding="utf-8")
    with pytest.raises(ValueError, match="prot"):
        config.load(str(p))
    p.write_text('{"port": ', encoding="utf-8")
    with pytest.raises(ValueError, match="server.json"):
        config.load(str(p))
    with pytest.raises(FileNotFoundError):                          # 指定的文件不存在：不生成默认的
        config.load(str(tmp_path / "lna.json"))
