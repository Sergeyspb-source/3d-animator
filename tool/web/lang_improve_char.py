"""«Models → Improve» on a released character (web/improve.py, category export:character): the texts (web.imp_rel_* and
the overview's row), merged into tool/lang/ru.json and en.json by `python lang_improve_char.py` with lang_web.merge
(appended at the end, changed ones replaced in place; CRLF and the one-space layout kept)."""
import sys
from pathlib import Path

import lang_web as LW

TEXTS = {
    "web.imp_rel_list": ("Готовые персонажи", "Released characters"),
    "web.imp_rel_none": ("Нет персонажей со своей моделью", "No character with its own model"),
    "web.imp_rel_cat": ("Персонаж (готовый)", "Character (released)"),
    "web.imp_rel": ("Готовый персонаж", "Released character"),
    "web.imp_rel_note": ("Правки идут прямо в его модель {0} в папке персонажа. Перед первой правкой прежняя модель сохраняется в {1} — «Вернуть как было» ставит её назад.",
                         "The changes go straight into its model {0} in the character's folder. Before the first one the model as it was is kept in {1} — «Put it back as it was» restores it."),
    "web.imp_rel_rebuild": ("Скелет собран на прежней модели — соберите его заново: «Персонаж → Скелет → По разметке → Собрать». Пока не соберёте, в примерочной и в игре прежние пальцы.",
                            "The skeleton was built on the model before the change — build it again: «Character → Skeleton → By landmarks → Build». Until then the fitting room and the game show the old fingers."),
    "web.imp_rel_rebuild_auto": ("Скелет (автоматический) собран на прежней модели — соберите его заново: «Персонаж → Скелет → Авто (UniRig)».",
                                 "The (automatic) skeleton was built on the model before the change — build it again: «Character → Skeleton → Auto (UniRig)»."),
    "web.imp_rel_keep_markup": ("Разметка, кулак и фаланги останутся: они по суставам, а не по точкам модели.",
                                "The markup, the fist and the phalanges stay: they are joints, not points of the model."),
    "web.imp_rel_keep_face": ("Правки лица и «Формы» лягут заново по месту точек; сборка напишет, сколько точек легло (на самих пальцах часть может не найтись).",
                              "The face's and «Shape» edits are laid again by the points' places; the build says how many were laid (on the fingers themselves some may be lost)."),
    "web.imp_rel_clips": ("Клипы ({0}) несут в себе прежнее тело, и примерочная берёт его оттуда — после сборки сделайте их снова («Анимации»).",
                          "The clips ({0}) hold the old body inside, and the fitting room takes it from there — make them again after the build («Animations»)."),
    "web.imp_rel_worn": ("Надетые вещи ({0}) останутся: их маски — по месту точек. Перчатки и наручи проверьте «Проверкой в движении».",
                         "The pieces worn ({0}) stay: their masks go by the points' places. Check gloves and bracers with «Check in motion»."),
    "web.imp_rel_weights": ("После сборки: «Персонаж → Веса → Перевесить пальцы» — кожа по фалангам на разделённых пальцах.",
                            "After the build: «Character → Weights → Reweight the fingers» — the skin by phalanx on the split fingers."),
    "web.imp_rel_to_skeleton": ("К скелету персонажа", "To the character's skeleton"),
    "web.imp_rel_rig_fresh": ("Скелет уже собран на новой модели.", "The skeleton is already built on the new model."),
    "web.imp_rel_norig": ("Скелета ещё нет: соберите его после правки.", "No skeleton yet: build it after the change."),
    "web.imp_rel_restore": ("Вернуть как было", "Put it back as it was"),
    "web.imp_rel_restore_tip": ("Модель персонажа — такой, какой была до «Улучшения» (из резервной копии). Скелет, собранный на правленой модели, потом соберите заново.",
                                "The character's model as it was before «Improve» (from the kept copy). A skeleton built on the changed model is to be built again then."),
    "web.imp_rel_restore_ask": ("Вернуть модель персонажа как было до «Улучшения»? Правки модели уйдут (метки разреза пальцев останутся).",
                                "Put the character's model back as it was before «Improve»? The model's changes go (the fingers' gap marks stay)."),
    "web.imp_rel_restored": ("Модель как была. Если скелет собирали на правленой — соберите его заново.",
                             "The model is as it was. If the skeleton was built on the changed one, build it again."),
    "web.ov_improve": ("Разделить пальцы, подтянуть модель к рисунку", "Split the fingers, bring the model closer to its drawing"),
    "web.ov_improve_note": ("«Модели → Улучшение» на модели персонажа; потом скелет собирается заново",
                            "«Models → Improve» on the character's model; its skeleton is built again after"),
}


if __name__ == "__main__":
    LW.TEXTS = TEXTS
    LW.REMOVED = ()
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "lang"
    for code, i in (("ru", 0), ("en", 1)):
        print(code, "added", LW.merge(root / f"{code}.json", i))
