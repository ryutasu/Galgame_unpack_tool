"""options.font_name：repack 自動把字型寫進 patch（合成資料）。"""
from galtl.engines.kirikiri import KiriKiriEngine, ks, xp3


def _game(tmp_path, tjs='userFace = "ＭＳ ゴシック";\r\n'):
    game, work, out = tmp_path / 'g', tmp_path / 'w', tmp_path / 'o'
    game.mkdir()
    work.mkdir()
    items = [
        (xp3.new_entry('system/Config.tjs'), ks.encode('var x = 1;\r\n' + tjs, 'krkr-mode1')),
        (xp3.new_entry('system/SysLoad.ks'),
         ks.encode('[font size=12 face="ＭＳ ゴシック" color=0xffffff]ロード[r]\r\n@deffont face=ＭＳゴシック\r\n', 'cp932')),
        (xp3.new_entry('scenario/a.ks'), ks.encode('[font face=x]こんにちは[p]\r\n', 'krkr-mode1')),
    ]
    xp3.write(str(game / 'data.xp3'), items)
    return game, work, out


def _patch(out):
    with xp3.Archive(str(out / 'patch.xp3')) as a:
        return {e.name.rsplit('/', 1)[-1]: ks.decode(a.read(e))[0] for e in a.entries}


def test_font_name_in_patch(tmp_path):
    game, work, out = _game(tmp_path)
    eng = KiriKiriEngine({'font_name': '微軟正黑體'})
    eng.unpack(game, work)
    assert eng.verify(work) == []
    es = eng.extract(work)
    es[[e.source for e in es].index('こんにちは')].target = '你好'
    eng.inject(work, es)
    eng.repack(work, out)
    files = _patch(out)
    assert files['Config.tjs'] == 'var x = 1;\r\nuserFace = "微軟正黑體";\r\n'
    assert files['SysLoad.ks'].startswith('[font size=12 face="微軟正黑體" color=0xffffff]')
    assert '@deffont face="微軟正黑體"' in files['SysLoad.ks']
    # 有譯文的腳本以譯文版本為底，不會蓋掉譯文
    assert '你好' in files['a.ks'] and 'face="微軟正黑體"' in files['a.ks']


def test_font_only_without_translation(tmp_path):
    game, work, out = _game(tmp_path)
    eng = KiriKiriEngine({'font_name': 'SimHei'})
    eng.unpack(game, work)
    eng.repack(work, out)  # 沒譯文也能只出字型 patch
    assert 'userFace = "SimHei"' in _patch(out)['Config.tjs']


def test_verify_reports_missing_userface(tmp_path):
    game, work, _ = _game(tmp_path, tjs='')
    eng = KiriKiriEngine({'font_name': 'SimHei'})
    eng.unpack(game, work)
    assert any('userFace' in p for p in eng.verify(work))
    assert KiriKiriEngine().verify(work) == []
