"""options.locale_free：免轉區打包（合成資料）。"""
import pytest

from galtl.engines.kirikiri import KiriKiriEngine, ks, xp3

FILT = {'shift': 3, 'add': 0, 'inv': False}


def _game(tmp_path):
    game, work = tmp_path / 'g', tmp_path / 'w'
    game.mkdir()
    work.mkdir()
    sj = lambda t: t.encode('cp932')   # noqa: E731
    xp3.write(str(game / 'data.xp3'), [
        (xp3.new_entry('system/Config.tjs'), sj('userFace = "ＭＳ ゴシック";\r\n')),
        (xp3.new_entry('system/Menu.tjs'), sj('var a = "メニュー";\r\n')),
        (xp3.new_entry('system/Later.tjs'), sj('var b = "古い";\r\n')),
        (xp3.new_entry('system/anim.asd'), b'@loop\r\n'),                       # 純 ASCII：不必轉
        (xp3.new_entry('system/Uni.tjs'), ks.encode('var c = "ユニ";\r\n', 'krkr-mode1')),
        (xp3.new_entry('scenario/a.ks'), sj('こんにちは[p]\r\nさようなら[p]\r\n')),
        (xp3.new_entry('$$$ 保護された書庫 ' * 30 + '.txt'), sj('警告文')),          # 防解包佔位檔：檔名超長，要略過
        (xp3.new_entry('image/bg.png'), bytes(range(256)))], filt=FILT)
    xp3.write(str(game / 'patch.xp3'), [                                       # 官方補丁已改成 Unicode
        (xp3.new_entry('Later.tjs'), ks.encode('var b = "新";\r\n', 'utf-16-le-bom'))], filt=FILT)
    return game, work


def _patch(out):
    with xp3.Archive(str(out / 'patch2.xp3')) as a:
        assert all(e.encrypted for e in a.entries) and a.detect_filter() == FILT   # 照原方式加密
        return {e.name: a.read(e, filt=FILT) for e in a.entries}


@pytest.mark.parametrize('lang, font', [('zh-Hant', 'Microsoft JhengHei'), ('zh-Hans', 'Microsoft YaHei')])
def test_locale_free_converts_all_cp932_text(tmp_path, lang, font):
    game, work = _game(tmp_path)
    eng = KiriKiriEngine({'locale_free': True, 'target_lang': lang})
    eng.unpack(game, work)
    es = eng.extract(work)
    es[0].target = '你好'
    eng.inject(work, es)
    eng.repack(work, tmp_path / 'o')
    files = _patch(tmp_path / 'o')
    assert sorted(files) == ['Config.tjs', 'Menu.tjs', 'a.ks', 'galtl_patch']
    for name in ('Config.tjs', 'Menu.tjs', 'a.ks'):
        assert files[name][:2] == b'\xff\xfe'
    assert ks.decode(files['Config.tjs'])[0] == f'userFace = "{font}";\r\n'
    assert ks.decode(files['a.ks'])[0] == '你好[p]\r\nさようなら[p]\r\n'      # 譯文版本不被原檔轉碼蓋掉
    assert eng.verify(work) == []


def test_locale_free_respects_font_name_and_is_off_by_default(tmp_path):
    game, work = _game(tmp_path)
    eng = KiriKiriEngine({'locale_free': True, 'font_name': 'SimSun'})
    eng.unpack(game, work)
    eng.repack(work, tmp_path / 'o')
    assert ks.decode(_patch(tmp_path / 'o')['Config.tjs'])[0] == 'userFace = "SimSun";\r\n'
    off = KiriKiriEngine()
    es = off.extract(work)
    es[0].target = '你好'
    off.inject(work, es)
    off.repack(work, tmp_path / 'o2')
    with xp3.Archive(str(tmp_path / 'o2' / 'patch2.xp3')) as a:
        assert [e.name for e in a.entries] == ['a.ks', 'galtl_patch']
