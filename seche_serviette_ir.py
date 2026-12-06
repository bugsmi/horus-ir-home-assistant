#!/usr/bin/env python3
"""Générateur / décodeur de codes IR Tuya pour le sèche-serviettes (télécommande notice "Horus").

Trame : en-tête 9000/4200 µs, 72 bits LSB first (marque 543 µs ; espace 543 = 0, 1585 = 1), marque finale.

  Oct0  mode (quartet haut) | 0x0A : 8=Fil pilote(Maison) 2=Chauffage(Étoile/soleil) 4=Minuterie 6=Chauffage+Minuterie A=Hors-gel
  Oct1  bits0-4 = consigne-15 (16..32 °C) | 0x20 = +0,5 °C | 0x40 = chauffage en marche | 0x80 = Auto-Boost (?)
  Oct2  0x07 constant
  Oct3  bit0 = Boost, bits1-2 = durée Boost (15/30/45/60 min)
        bit3 = Dryer, bits4-5 = durée Dryer (30 min/1h/1h30/2h)
  bits 32-59  P1-ON, P1-OFF, P2-ON, P2-OFF : 4 x 7 bits, en quarts d'heure
  bits 60-64  heure de l'horloge (0-23)
  bits 65-70  minutes de l'horloge (0-59)
  bit  71     parité impaire (nombre total de bits à 1 impair)

Usage :
  python3 seche_serviette_ir.py decode <code_tuya>
  python3 seche_serviette_ir.py gen --mode chauffage --temp 22 [--off] [--boost 15] [--dryer 30] [--heure 07:30]
"""
import argparse, base64, datetime, sys

MODES = {'filpilote': 0x8, 'maison': 0x8, 'chauffage': 0x2, 'etoile': 0x2, 'minuterie': 0x4,
         'chauffage+minuterie': 0x6, 'horsgel': 0xA}
MODES_INV = {0x8: 'fil pilote (Maison)', 0x2: 'chauffage (Étoile/soleil)', 0x4: 'minuterie',
             0x6: 'chauffage+minuterie', 0xA: 'hors-gel'}
BOOST = {15: 0, 30: 1, 45: 2, 60: 3}
DRYER = {30: 0, 60: 1, 90: 2, 120: 3}
T_HDR, T_HDR_SP, T_MARK, T_0, T_1 = 9000, 4200, 543, 543, 1585


# ---------- compression Tuya (FastLZ niveau 1) ----------
def tuya_decompress(data):
    out = bytearray(); i = 0
    while i < len(data):
        h = data[i]; i += 1; L = h >> 5
        if L == 0:
            n = h + 1; out += data[i:i + n]; i += n
        else:
            if L == 7: L += data[i]; i += 1
            d = ((h & 0x1f) << 8) + data[i] + 1; i += 1
            for _ in range(L + 2): out.append(out[-d])
    return bytes(out)


def tuya_compress(raw):
    """Encodage sans compression (blocs littéraux) : valide pour les émetteurs Tuya."""
    out = bytearray()
    for i in range(0, len(raw), 32):
        chunk = raw[i:i + 32]; out.append(len(chunk) - 1); out += chunk
    return bytes(out)


def pulses_to_tuya(p):
    raw = b''.join(int(x).to_bytes(2, 'little') for x in p)
    return base64.b64encode(tuya_compress(raw)).decode()


def tuya_to_bits(code):
    raw = tuya_decompress(base64.b64decode(code))
    p = [raw[k] | raw[k + 1] << 8 for k in range(0, len(raw) - 1, 2)]
    return ''.join('1' if s > 1000 else '0' for s in p[3::2][:72])


# ---------- trame ----------
def put(bits, pos, n, val):
    for k in range(n): bits[pos + k] = (val >> k) & 1


def get(bits, pos, n):
    return sum(int(bits[pos + k]) << k for k in range(n))


def build(mode='filpilote', temp=22.0, on=True, autoboost=False, boost=None, dryer=None,
          p1=('06:30', '08:30'), p2=('18:30', '20:00'), heure=None):
    b = [0] * 72
    put(b, 0, 8, (MODES[mode] << 4) | 0x0A)
    t = int(temp); half = (temp - t) >= 0.5
    if not 16 <= t <= 32: raise ValueError('consigne 16..32 °C')
    put(b, 8, 5, t - 15); b[13] = int(half); b[14] = int(on); b[15] = int(autoboost)
    put(b, 16, 8, 0x07)
    if boost: b[24] = 1; put(b, 25, 2, BOOST[boost])
    if dryer: b[27] = 1; put(b, 28, 2, DRYER[dryer])
    q = lambda s: (int(s[:2]) * 60 + int(s[3:])) // 15
    for k, v in enumerate((*p1, *p2)): put(b, 32 + 7 * k, 7, q(v))
    hh = heure or datetime.datetime.now().strftime('%H:%M')
    put(b, 60, 5, int(hh[:2])); put(b, 65, 6, int(hh[3:]))
    b[71] = 1 - (sum(b[:71]) % 2)  # parité impaire
    return b


def bits_to_pulses(b):
    p = [T_HDR, T_HDR_SP]
    for x in b: p += [T_MARK, T_1 if x else T_0]
    return p + [T_MARK]


def describe(bits):
    b = [int(x) for x in bits]
    if len(b) < 72: return 'trame incomplète (%d bits)' % len(b)
    o = []
    o.append(MODES_INV.get(get(b, 4, 4), '?%X' % get(b, 4, 4)))
    o.append('%.1f °C' % (get(b, 8, 5) + 15 + 0.5 * b[13]))
    o.append('MARCHE' if b[14] else 'ARRÊT chauffage')
    if b[15]: o.append('Auto-Boost')
    if b[24]: o.append('Boost %d min' % [15, 30, 45, 60][get(b, 25, 2)])
    if b[27]: o.append('Dryer %s' % ['30 min', '1 h', '1 h 30', '2 h'][get(b, 28, 2)])
    hm = lambda v: '%02d:%02d' % (v * 15 // 60, v * 15 % 60)
    pr = [hm(get(b, 32 + 7 * k, 7)) for k in range(4)]
    o.append('P1 %s-%s P2 %s-%s' % tuple(pr))
    o.append('horloge %02d:%02d' % (get(b, 60, 5), get(b, 65, 6)))
    o.append('parité OK' if sum(b) % 2 == 1 else 'PARITÉ FAUSSE')
    return ' | '.join(o)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest='cmd', required=True)
    d = sp.add_parser('decode'); d.add_argument('code')
    g = sp.add_parser('gen')
    g.add_argument('--mode', default='filpilote', choices=list(MODES))
    g.add_argument('--temp', type=float, default=22)
    g.add_argument('--off', action='store_true')
    g.add_argument('--autoboost', action='store_true')
    g.add_argument('--boost', type=int, choices=list(BOOST))
    g.add_argument('--dryer', type=int, choices=list(DRYER), help='minutes : 30 60 90 120')
    g.add_argument('--heure', help='HH:MM (défaut : maintenant)')
    a = ap.parse_args()
    if a.cmd == 'decode':
        print(describe(tuya_to_bits(a.code.split('→')[-1].strip())))
    else:
        b = build(a.mode, a.temp, not a.off, a.autoboost, a.boost, a.dryer, heure=a.heure)
        print(describe(b)); print(pulses_to_tuya(bits_to_pulses(b)))
