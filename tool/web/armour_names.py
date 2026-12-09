"""The names of armour and clothing pieces, Russian -> English, for a kit's parts (Модели → Разобрать набор).

A file name keeps only Latin letters (sf3d_tool.slug): «наплечник» came out «asset». Here a Russian name is looked up
(whole word or its beginning: «наруч», «наручи» -> bracer) and else transliterated. The English names are the words the
armour fitting guesses the body part by (landmark_editor WEAR_NAMES: cuirass, pauldron, bracer, gauntlet, greave,
cuisse, sabaton/boot, helmet, skirt/tasset, knee/poleyn, elbow/couter, rerebrace), so a part named so here goes onto
its place by itself in «Экипировка»."""
import re

# (English file name, Russian name, other Russian words that mean it)
ARMOUR = [
    ("cuirass", "нагрудник", ("кираса", "панцирь", "доспех")),
    ("backplate", "наспинник", ()),
    ("pauldron", "наплечник", ("наплеч",)),
    ("rerebrace", "плечевой щиток", ("плечо",)),
    ("couter", "налокотник", ("локоть",)),
    ("bracer", "наруч", ("наручи", "предплечье")),
    ("gauntlet", "латная перчатка", ("рукавица",)),
    ("glove", "перчатка", ("перчатки",)),
    ("helmet", "шлем", ("каска",)),
    ("gorget", "горжет", ("ворот", "шея")),
    ("tasset", "набедренная юбка", ("юбка", "тассеты")),
    ("cuisse", "набедренник", ("бедро",)),
    ("poleyn", "наколенник", ("колено",)),
    ("greave", "поножи", ("поножа", "голень")),
    ("sabaton", "латный ботинок", ("башмак",)),
    ("boot", "сапог", ("сапоги", "ботинок", "ботинки", "обувь")),
    ("mail", "кольчуга", ("кольчужный", "хауберк")),
    ("belt", "пояс", ("ремень",)),
    ("cloak", "плащ", ("накидка",)),
    ("hood", "капюшон", ()),
    ("shield", "щит", ()),
    ("sword", "меч", ()),
    ("axe", "топор", ()),
    ("mace", "булава", ()),
    ("spear", "копьё", ("копье",)),
    ("bow", "лук", ()),
    ("quiver", "колчан", ()),
    ("sheath", "ножны", ()),
    ("bag", "сумка", ("мешок",)),
    ("head", "голова", ()),
    ("body", "тело", ()),
    ("hand", "кисть", ("рука",)),
    ("left", "левый", ("левая", "левое", "левые", "лев")),
    ("right", "правый", ("правая", "правое", "правые", "прав")),
]
TR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
              ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u",
               "f", "kh", "ts", "ch", "sh", "shch", "", "y", "", "e", "yu", "ya"]))


def table() -> list:
    """[{en, ru}] for the page's suggestions"""
    return [{"en": en, "ru": ru, "alt": list(alt)} for en, ru, alt in ARMOUR]


def _word(w: str) -> str:
    """one Russian word -> its English name (whole, then its beginning, then the dictionary word beginning with it), else
    transliterated"""
    for en, ru, alt in ARMOUR:
        if w == ru or w in alt:
            return en
    for en, ru, alt in ARMOUR:   # («наручи», «шлемы»: a word that begins with one of the names)
        for x in (ru, *alt):
            if " " not in x and len(x) >= 3 and w.startswith(x):
                return en
    for en, ru, alt in ARMOUR:   # («нагруд» typed short: the name that begins with it)
        for x in (ru, *alt):
            if len(w) >= 4 and x.startswith(w):
                return en
    return "".join(TR.get(c, c) for c in w)


def file_name(name: str) -> str:
    """a part's name as given -> a file name of Latin letters (наплечник левый -> pauldron_left; «Наруч 2» -> bracer_2)"""
    t = (name or "").strip().lower()
    for en, ru, alt in ARMOUR:   # (a phrase in the dictionary as a whole: «латная перчатка»)
        for x in (ru, *alt):
            if " " in x and x in t:
                t = t.replace(x, en)
    t = " ".join(_word(w) if re.search(r"[а-яё]", w) else w for w in re.split(r"[\s_\-]+", t) if w)
    return re.sub(r"[^a-z0-9_]+", "_", t).strip("_")
