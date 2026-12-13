"""各作巨集的通用規則：引號內的 ]、未寫完的標籤、選項屬性文字、多立繪標籤、條件語音（合成資料）。"""
import pytest

from galtl.engines.kirikiri import ks

KAG = {
    'voice': {'setag': {'attr': 'item', 'when': {'cmd': 'voice'}}},
    'bg': {'bgtag': 'item'},
    'sprite': {'char1tag': 'item', 'char2tag': ['item1', 'item2']},
    'sprite_replace': ['char1tag', 'char2tag'],
    'off_values': ['off'],
    'speaker': [r'^\s*\[charnmtag\s+item=["\']?(?P<name>[^"\'\]]*?)["\']?\s*\]'],
    'speaker_end': ['pr'],
    'text_attrs': {'menutag': ['item1', 'item2', 'item3']},
}
SRC = ('[trans rule="&tf.r[0]" time=1]\r\n'          # 引號內有 ]：整行都是標籤
       '[nexttag sid=A item=B\r\n'                    # 沒寫完的標籤：不是本文
       '[bgtag item=bg01][char2tag item1=A1 item2=B1]\r\n'
       '[charnmtag item="甲"]\r\n[setag cmd=voice item="v01"]\r\n'
       '一行目[pr]\r\n'
       '二行目[pr]\r\n'
       '[setag item=se01][char1tag item=C1]\r\n'
       '三行目[pr]\r\n'
       '[char1tag item=off][bgtag item=off][image layer=0 storage="&f.x"]\r\n'
       '四行目[pr]\r\n'
       '[menutag item1="はい" item2=いいえ]\r\n')


def test_rules_and_choice_units():
    us = ks.units(SRC, ks.rules(KAG))
    assert [(u.kind, u.text, u.speaker) for u in us] == [
        ('text', '一行目', '甲'), ('text', '二行目', ''), ('text', '三行目', ''), ('text', '四行目', ''),
        ('choice', 'はい', ''), ('choice', 'いいえ', '')]
    assert [u.meta for u in us[:4]] == [
        {'voice': 'v01', 'bg': 'bg01', 'sprites': ['A1', 'B1']},
        {'bg': 'bg01', 'sprites': ['A1', 'B1']},
        {'bg': 'bg01', 'sprites': ['C1']},       # se01 不是語音；char1tag 先清掉 char2tag 的兩張
        {}]                                     # off 清除；&… 的 TJS 式不當資源


def test_apply_choices_on_same_line():
    raw = ks.encode(SRC, 'cp932')
    us = ks.units(SRC, ks.rules(KAG))
    c1, c2 = us[4], us[5]
    out = ks.apply(raw, {(c1.line, c1.start): ('はい', '是'), (c2.line, c2.start): ('いいえ', '不 要'),
                         us[0].line: ('一行目', '第一行')}, ks.rules(KAG))
    text = ks.decode(out)[0]
    assert '[menutag item1="是" item2="不 要"]' in text and '第一行[pr]' in text
    again = ks.units(text, ks.rules(KAG))
    assert [u.text for u in again if u.kind == 'choice'] == ['是', '不 要']
    with pytest.raises(ValueError) as err:
        ks.apply(raw, {(c1.line, c1.start): ('はい', '是"')}, ks.rules(KAG))
    assert 'はい' not in str(err.value)


def test_engine_choice_roundtrip(tmp_path):
    from galtl.engines.kirikiri import KiriKiriEngine, xp3
    game, work = tmp_path / 'g', tmp_path / 'w'
    game.mkdir()
    work.mkdir()
    xp3.write(str(game / 'data.xp3'), [(xp3.new_entry('scenario/a.ks'), ks.encode(SRC, 'cp932'))],
              filt={'const': 0})                # 標了加密旗標但內容是明文
    eng = KiriKiriEngine({'kag': KAG})
    eng.unpack(game, work)
    es = eng.extract(work)
    ch = [e for e in es if e.meta['kind'] == 'choice']
    assert [e.note for e in ch] == ['選項', '選項'] and all('col' in e.meta for e in ch)
    ch[1].target = '否'
    eng.inject(work, es)
    eng.repack(work, tmp_path / 'o')
    with xp3.Archive(str(tmp_path / 'o' / 'patch.xp3')) as a:
        assert a.detect_filter() == {'const': 0}
        text = ks.decode(a.read(a.entries[0], filt={'const': 0}))[0]
    assert '[menutag item1="はい" item2="否"]' in text
