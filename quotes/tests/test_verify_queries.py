"""校验器应区分整机、品类、无成交和仅有附件的范围。"""
from contextlib import closing

import pytest

from app import db, fds, masking
from app.web import server
from scripts import verify_free, verify_home
from .test_chat import _seed


@pytest.mark.parametrize("script", [verify_home, verify_free])
def test_verifier_device_scopes(monkeypatch, script):
    with closing(_seed()) as conn:
        db.insert_quote_items(conn, 1, "BAIC", [
            dict(category=cat, product_name=name, supplier="模拟", unit_price=100,
                 currency="CNY", unit="套", tax_included=0, price_status=status)
            for cat, name, status in [
                ("Timer", "自动钢点焊机", "历史报价"),
                ("Timer", "群控软件", "成交价"),
                (fds.DRILL, "FDS　自流钻系统", "成交价"),
                (fds.DRILL, "输钉管", "本次报价"),
                (fds.LINE, "备件包", "历史报价"),
            ]
        ])
        conn.commit()
        monkeypatch.setattr(server, "get_conn", lambda: conn)
        monkeypatch.setattr(server, "get_query_llm", lambda: pytest.fail("意外调用模型"))
        monkeypatch.setattr(masking, "_enabled", False)
        result = script.verify(conn)
        assert result["pairs"] == 4
        if script is verify_home:
            assert result["queries"] == 27
            # 项目全部 6 行各查三次，按品类及项目品类再查七轴、焊机和自流钻。
            assert result["checked_rows"] == 6 * 3 + 2 * (3 + 2 + 3)
        else:
            assert result["pair"] == 16
            assert result["simulated"] == 4
