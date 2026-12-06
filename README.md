# Remplacer la télécommande IR d'un sèche-serviettes par Home Assistant

**But :** remplacer la télécommande infrarouge d'un chauffage (sèche-serviettes soufflant de salle de bain
**De'Longhi / DL Radiators**, télécommande **Horus 550S340000**) par **Home Assistant** : la télécommande IR
a été **décodée**, puis intégrée dans Home Assistant (scripts, automatisation, carte de tableau de bord).

Retour d'expérience — décembre 2026. Le protocole IR est **entièrement décodé** et vérifié sur l'appareil :
Home Assistant peut envoyer **n'importe quelle commande** (mode, consigne au demi-degré, Boost, Séchage)
sans apprendre les touches une par une.

![Télécommande Horus 550S340000](telecommande-horus.jpg)

*Télécommande Horus 550S340000 : ⌂ = Fil pilote, ✱ = Hors-gel, AUTO = Auto-Boost ; en haut, Séchage (gauche), Marche/Arrêt (centre), Boost (droite).*

## Matériel

- Sèche-serviettes soufflant De'Longhi / DL Radiators, télécommande IR à écran LCD **Horus 550S340000**
  (notice « Horus gris »), raccordé au fil pilote.
- Un module fil pilote Zigbee (ici un NodOn) pour les plannings : il reste le maître du chauffage.
- Un émetteur IR Zigbee Tuya (type ZS06 / UFO-R11) dans Zigbee2MQTT. Tout émetteur qui accepte
  un code au format Tuya (base64) convient.

## Le point clé : la télécommande envoie un ÉTAT, pas une touche

À chaque appui, la télécommande envoie **tout son état** en une trame de 72 bits :
mode, consigne, marche/arrêt, Boost, Séchage, programmes P1/P2, **puis l'heure de son horloge** et un bit de parité.

Conséquences pratiques :

- Deux appuis sur la même touche à des minutes différentes donnent **deux codes différents** (l'heure change) :
  c'est normal, ce n'est pas une somme de contrôle.
- Un code appris dans un mode **ramène l'appareil dans ce mode**. Un « Boost » appris en mode Chauffage
  sort l'appareil du fil pilote. C'est le piège principal.
- Pour arrêter un Boost ou un Séchage, il suffit d'envoyer une trame **sans** Boost/Séchage.

## Format de la trame

Physique : en-tête 9000 µs / 4200 µs, puis 72 bits envoyés poids faible d'abord
(impulsion 543 µs ; pause 543 µs = 0, 1585 µs = 1), puis une impulsion finale. Codes Tuya = base64 d'une suite
de durées 16 bits little-endian, compressée FastLZ (des blocs littéraux non compressés sont acceptés à l'émission).

| Bits | Champ | Valeurs |
|---|---|---|
| 0-3 | constante | `0xA` |
| 4-7 | mode | `8` Fil pilote (⌂ maison) · `2` Chauffage (soleil) · `4` Minuterie · `6` Chauffage + Minuterie · `A` Hors-gel |
| 8-12 | consigne − 15 | 1 = 16 °C … 17 = 32 °C |
| 13 | demi-degré | 1 = +0,5 °C |
| 14 | chauffage en marche | 0 = arrêt (veille) |
| 15 | Auto-Boost | mode Chauffage uniquement |
| 16-23 | constante | `0x07` |
| 24 / 25-26 | Boost / durée | 0 = 15, 1 = 30, 2 = 45, 3 = 60 min |
| 27 / 28-29 | Séchage (Dryer) / durée | 0 = 30 min, 1 = 1 h, 2 = 1 h 30, 3 = 2 h |
| 30-31 | inconnu | 0 |
| 32-59 | P1-ON, P1-OFF, P2-ON, P2-OFF | 4 × 7 bits, en quarts d'heure (usine : 06:30, 08:30, 18:30, 20:00) |
| 60-64 | heure de l'horloge | 0-23 |
| 65-70 | minutes de l'horloge | 0-59 |
| 71 | parité impaire | nombre total de bits à 1 impair |

Exemple : `8A 47 07 01 …` = Fil pilote, 22 °C, en marche, Boost 15 min.

## Générer un code

Script Python 3 sans dépendance `seche_serviette_ir.py` (fourni à côté de ce document) :

```
python3 seche_serviette_ir.py gen --mode filpilote --temp 22 --boost 15
python3 seche_serviette_ir.py gen --mode filpilote --temp 22 --dryer 30
python3 seche_serviette_ir.py gen --mode filpilote --temp 22 --off
python3 seche_serviette_ir.py decode <code appris>
```

Options : `--mode filpilote|chauffage|minuterie|chauffage+minuterie|horsgel`, `--temp 16..32` (pas de 0,5),
`--off`, `--boost 15|30|45|60`, `--dryer 30|60|90|120`, `--autoboost`, `--heure HH:MM`.
La sortie est un code Tuya à envoyer tel quel. Les codes générés ont été **validés sur l'appareil**.

## Intégration Home Assistant

### Envoi d'un code

Avec Zigbee2MQTT, l'émetteur Tuya reçoit le code par MQTT
(remplacer `TelecommandeIR_SdB` par le nom de l'émetteur) :

```yaml
action: mqtt.publish
data:
  topic: zigbee2mqtt/TelecommandeIR_SdB/set
  payload: '{"ir_code_to_send": "<code Tuya>"}'
```

### Les scripts

Principe : **toutes les commandes du quotidien sont envoyées en mode Fil pilote, chauffage en marche**.
Ainsi, à la fin d'un Boost ou d'un Séchage, l'appareil reprend seul les ordres du fil pilote.

| Script | Trame envoyée | Commande de génération |
|---|---|---|
| Mettre en Fil pilote | Fil pilote 22 °C | `gen --mode filpilote --temp 22` |
| Boost 15 min | Fil pilote 22 °C + Boost 15 min | `gen --mode filpilote --temp 22 --boost 15` |
| Séchage 30 min | Fil pilote 22 °C + Séchage 30 min | `gen --mode filpilote --temp 22 --dryer 30` |
| Arrêter Boost / Séchage | Fil pilote 22 °C (sans fonction) | = script « Mettre en Fil pilote » |
| Hors-gel | Hors-gel | `gen --mode horsgel` |

En mode Fil pilote, la consigne envoyée (22 °C) sert de consigne Confort ; l'éco, le hors-gel et l'arrêt
viennent du module fil pilote.

Exemple de script (Séchage) :

```yaml
alias: Salle de bain - Séchage des serviettes (30 min)
icon: mdi:towel
mode: single
sequence:
  - alias: Fil pilote 22 °C en marche + Séchage 30 min
    action: mqtt.publish
    data:
      topic: zigbee2mqtt/TelecommandeIR_SdB/set
      payload: '{"ir_code_to_send": "<code généré>"}'
```

Le script « Arrêter » appelle simplement le script « Mettre en Fil pilote » :

```yaml
alias: Salle de bain - Arrêt du Boost / Séchage
icon: mdi:fan-off
mode: single
sequence:
  - action: script.turn_on
    target:
      entity_id: script.sdb_seche_serviettes_fil_pilote
```

### Remettre le fil pilote automatiquement

Après une coupure de courant l'appareil peut rester en veille (voyant rouge). Une automatisation renvoie le code
Fil pilote, deux fois à 20 s d'écart (un émetteur sur piles peut être endormi) :

```yaml
alias: Salle de bain — Sèche-serviettes remis en mode Fil pilote (IR)
mode: single
max_exceeded: silent
triggers:
  - trigger: time
    at: "03:05:00"
  - trigger: state
    entity_id: switch.therm_fil_sdb      # alimentation du sèche-serviettes
    from: "off"
    to: "on"
    for: { seconds: 20 }
  - trigger: homeassistant
    event: start
conditions:
  - condition: state
    entity_id: switch.therm_fil_sdb
    state: "on"
actions:
  - action: script.turn_on
    target: { entity_id: script.sdb_seche_serviettes_fil_pilote }
  - delay: { seconds: 20 }
  - action: script.turn_on
    target: { entity_id: script.sdb_seche_serviettes_fil_pilote }
```

### La carte du tableau de bord

```yaml
type: entities
title: 🛁 Sèche-serviettes SdB
entities:
  - entity: select.therm_fil_sdb_pilot_wire_mode
    name: Ordre fil pilote
  - entity: sensor.temp_sdb_temperature
    name: Température SdB
  - type: section
    label: Télécommande IR
  - type: button
    entity: script.sdb_seche_serviettes_fil_pilote
    name: Remettre en Fil pilote
    icon: mdi:home-thermometer
    action_name: Envoyer
  - type: button
    entity: script.sdb_boost_marche
    name: Boost 15 min
    icon: mdi:fan
    action_name: Lancer
  - type: button
    entity: script.sdb_sechage_serviettes
    name: Séchage 30 min
    icon: mdi:towel
    action_name: Lancer
  - type: button
    entity: script.sdb_boost_arret
    name: Arrêter Boost / Séchage
    icon: mdi:fan-off
    action_name: Arrêter
  - type: button
    entity: script.sdb_seche_serviettes_hors_gel
    name: Hors-gel (quitte le fil pilote)
    icon: mdi:snowflake
    action_name: Envoyer
    tap_action:
      action: perform-action
      perform_action: script.turn_on
      target:
        entity_id: script.sdb_seche_serviettes_hors_gel
      confirmation:
        text: Passer en Hors-gel ? L'appareil n'obéira plus au fil pilote.
```

## Pièges rencontrés

- **Symboles de la télécommande** : la maison (⌂) est le Fil pilote, le soleil est le mode Chauffage.
- **Codes appris « au hasard »** : un Boost appris alors que la télécommande était en mode Chauffage renvoie
  l'appareil en mode Chauffage à chaque utilisation. Décoder un code appris avant de l'utiliser
  (`seche_serviette_ir.py decode`).
- **Deuxième appui sur Boost** : il renvoie la même trame (à l'heure près) ; pour arrêter, envoyer une trame sans Boost.
- **Séchage seul** depuis la télécommande : il coupe le chauffage (bit 14 à 0) ; à la fin, l'appareil reste
  en veille. Envoyer plutôt « Fil pilote en marche + Séchage ».
- **Auto-Boost** : n'existe qu'en mode Chauffage, donc incompatible avec le fil pilote.

## Points non décodés

Température de la minuterie (touche 7), octet constant `0x07`, bits 30-31. Les champs P1/P2 sont déduits des
valeurs d'usine. Rien de cela n'est utile en mode Fil pilote.
