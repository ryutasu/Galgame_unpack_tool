# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mjo_lib


def dump(path):
    m = mjo_lib.Mjo(path)
    ins = mjo_lib.decode(m.code)
    print('%s: entries=%s lines=%d datalen=%d ins=%d truncated=%s' % (
        os.path.basename(path), [('%08x' % h, o) for h, o in m.entrypoints],
        m.lines, m.datalen, len(ins), m.truncated))
    return m, ins


if __name__ == '__main__':
    m, ins = dump(sys.argv[1])
    lim = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    for (off, op, kind, *rest) in ins[:lim]:
        if kind in ('text', 'pushstr'):
            try:
                s = rest[0].decode('cp932')
            except Exception:
                s = repr(rest[0])
            print('%06x %-12s %r' % (off, kind, s))
        else:
            print('%06x %-12s %s' % (off, kind, rest))
