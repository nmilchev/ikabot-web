"""N-346: compares the buildings' table kept in the hub with ika-tools' and, when asked, writes the new one.

    python manage.py update_building_tables            # only shows the differences
    python manage.py update_building_tables --write    # keeps the previous file aside and writes the new one

The file lives in the repository (data/edificios.json): after --write, the change goes in a commit.
"""
from __future__ import annotations

import json
import os
import shutil

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.jobs.services import building_tables
from apps.jobs.services.construction_preview import BUILDING_TO_IKA_TOOLS, IKA_TOOLS_URL, fetch_ika_tools_tables


def table_differences(old: dict, new: dict) -> tuple[list[str], list[str]]:
    """(levels that disappeared, rows that changed) between the kept table and the new one."""
    lost, changes = [], []
    for name in sorted(set(old) | set(new)):
        before = {row.get("level"): row for row in old.get(name, [])}
        after = {row.get("level"): row for row in new.get(name, [])}
        if set(before) - set(after):
            lost.append(f"{name}: {len(set(before) - set(after))} nível(is) sumiram")
        for level in sorted(after, key=lambda value: int(value or 0)):
            if before.get(level) != after[level]:
                changes.append(f"{name} nível {level}: {before.get(level, 'novo')} -> {after[level]}")
    return lost, changes


class Command(BaseCommand):
    help = "Atualiza a tabela de edifícios guardada no hub a partir do ika-tools."

    def add_arguments(self, parser):
        parser.add_argument("--write", action="store_true", help="substitui a cópia guardada")

    def handle(self, *args, **options):
        try:
            new = fetch_ika_tools_tables()
        except Exception as exc:  # noqa: BLE001 - any failure leaves the kept copy untouched
            raise CommandError(f"Não consegui ler o ika-tools ({exc}). A cópia guardada não foi tocada.")
        old = building_tables.load_building_tables() or {}

        lost, changes = table_differences(old, new)
        self.stdout.write(f"Prédios: {len(old)} guardados, {len(new)} no ika-tools. Linhas diferentes: {len(changes)}.")
        for line in lost + changes[:30]:
            self.stdout.write("  " + line)

        if not options["write"]:
            self.stdout.write("Nada foi gravado. Use --write para substituir a cópia.")
            return
        lost += building_tables.table_problems(new, BUILDING_TO_IKA_TOOLS.values())
        if lost:
            for line in lost[:10]:
                self.stdout.write("  " + line)
            raise CommandError("A tabela nova está incompleta; a cópia guardada foi mantida.")
        if not changes:
            self.stdout.write("Nada a gravar.")
            return

        path = building_tables.TABLE_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            shutil.copy2(path, path.with_name(f"{path.name}.bak-{timezone.now():%Y%m%d-%H%M}"))
        temporary = path.with_name(path.name + ".new")
        temporary.write_text(
            json.dumps({"source": IKA_TOOLS_URL, "saved_at": timezone.localdate().isoformat(),
                        "levels": {name: len(rows) for name, rows in new.items()}, "tables": new},
                       ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(temporary, path)
        self.stdout.write(f"Tabela gravada em {path}. O hub passa a usá-la sem reiniciar; leve o arquivo para um commit.")
