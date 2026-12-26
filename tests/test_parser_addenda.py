"""Wave 2b — addenda/change detection (``diff_lv``) tests.

DB-free: only synthetic inline ONLV XML, parsed via the legacy dialect path.
"""

from __future__ import annotations

import pytest

from domains.construction.parser_onlv import (
    LvDiff,
    ONLVParseResult,
    diff_lv,
    parse_onlv,
)
from spec.contracts.tender import StructuredTender

# ---------------------------------------------------------------------------
# Synthetic ONLV builder (mirrors the real multi_level.onlv structure)
# ---------------------------------------------------------------------------


def _pos(
    nr: str,
    kurztext: str,
    menge: str,
    einheit: str = "m3",
    langtext: str = "",
) -> str:
    lang = f"<Langtext>{langtext}</Langtext>" if langtext else ""
    return (
        f'<Position Nr="{nr}" Positionsart="Grundposition">'
        f"<Kurztext>{kurztext}</Kurztext>{lang}"
        f"<Menge>{menge}</Menge><Einheit>{einheit}</Einheit></Position>"
    )


def _ulg(nr: str, bezeichnung: str, positions: str) -> str:
    return (
        f'<Unterleistungsgruppe Nr="{nr}" Bezeichnung="{bezeichnung}">'
        f"<Positionen>{positions}</Positionen></Unterleistungsgruppe>"
    )


def _onlv(*ulgs: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<ONLV version="A2063" sprachcode="de">
  <Kopf><Bezeichnung>Addenda Testprojekt</Bezeichnung></Kopf>
  <Hauptgruppen>
    <Hauptgruppe Nr="01" Bezeichnung="Hochbau">
      <Obergruppen>
        <Obergruppe Nr="01" Bezeichnung="Rohbau">
          <Leistungsgruppen>
            <Leistungsgruppe Nr="01" Bezeichnung="Erdarbeiten">
              <Unterleistungsgruppen>{"".join(ulgs)}</Unterleistungsgruppen>
            </Leistungsgruppe>
          </Leistungsgruppen>
        </Obergruppe>
      </Obergruppen>
    </Hauptgruppe>
  </Hauptgruppen>
</ONLV>"""


def _parse(xml: str) -> StructuredTender:
    return parse_onlv(xml, source_document_id="addenda-test").tender


ULG_AUSCHUB = _ulg("01", "Aushub", _pos("01", "Aushub Maschinell", "250,000"))
ULG_EINMESSEN = _ulg("02", "Einmessen", _pos("01", "Einmessen", "5,000", einheit="m2"))


# ---------------------------------------------------------------------------
# 1. Identical documents / reordering
# ---------------------------------------------------------------------------


class TestEmptyDiff:
    def test_identical_docs_all_empty(self):
        xml = _onlv(ULG_AUSCHUB)
        diff = diff_lv(_parse(xml), _parse(xml))
        assert isinstance(diff, LvDiff)
        assert diff.added == []
        assert diff.removed == []
        assert diff.changed == []
        assert diff.has_changes is False

    def test_reordered_positions_not_a_change(self):
        """Same positions in different document order -> empty diff.

        Identity is the position key, not list order: swapping the two ULG
        blocks keeps every position_number stable, so nothing changes.
        """
        old = diff_lv(
            _parse(_onlv(ULG_AUSCHUB, ULG_EINMESSEN)), _parse(_onlv(ULG_EINMESSEN, ULG_AUSCHUB))
        )
        assert old.has_changes is False
        assert old.added == []
        assert old.removed == []
        assert old.changed == []

    def test_accepts_parse_result_objects_directly(self):
        xml = _onlv(ULG_AUSCHUB)
        old_result: ONLVParseResult = parse_onlv(xml, source_document_id="addenda-test")
        new_result: ONLVParseResult = parse_onlv(xml, source_document_id="addenda-test")
        assert diff_lv(old_result, new_result).has_changes is False


# ---------------------------------------------------------------------------
# 2. Added / removed positions (keyed, order-independent)
# ---------------------------------------------------------------------------


class TestAddedRemoved:
    def test_added_position(self):
        old_xml = _onlv(ULG_AUSCHUB)
        new_xml = _onlv(
            _ulg(
                "01",
                "Aushub",
                _pos("01", "Aushub Maschinell", "250,000")
                + _pos("02", "Bodenaustausch", "100,000", einheit="m2"),
            )
        )
        diff = diff_lv(_parse(old_xml), _parse(new_xml))
        assert [p.position_number for p in diff.added] == ["01.01.01.01.02"]
        assert diff.removed == []
        assert diff.changed == []

    def test_missing_key_in_new_is_removed(self):
        old_xml = _onlv(ULG_AUSCHUB, ULG_EINMESSEN)
        new_xml = _onlv(ULG_AUSCHUB)
        diff = diff_lv(_parse(old_xml), _parse(new_xml))
        assert [p.position_number for p in diff.removed] == ["01.01.01.02.01"]
        assert diff.added == []
        assert diff.changed == []

    def test_added_and_removed_in_one_diff(self):
        old_xml = _onlv(ULG_AUSCHUB)
        new_xml = _onlv(_ulg("01", "Aushub", _pos("02", "Neu dazugekommen", "10,000")))
        diff = diff_lv(_parse(old_xml), _parse(new_xml))
        assert [p.position_number for p in diff.added] == ["01.01.01.01.02"]
        assert [p.position_number for p in diff.removed] == ["01.01.01.01.01"]
        assert diff.changed == []


# ---------------------------------------------------------------------------
# 3. Changed positions (kurztext / quantity / unit / langtext)
# ---------------------------------------------------------------------------


class TestChanged:
    def test_kurztext_edit(self):
        old_xml = _onlv(ULG_AUSCHUB)
        new_xml = _onlv(
            _ulg("01", "Aushub", _pos("01", "Aushub Maschinell inkl. Abtransport", "250,000"))
        )
        diff = diff_lv(_parse(old_xml), _parse(new_xml))
        assert len(diff.changed) == 1
        change = diff.changed[0]
        assert change.position_number == "01.01.01.01.01"
        assert change.changed_fields == ["kurztext"]
        assert change.old.kurztext == "Aushub Maschinell"
        assert change.new.kurztext == "Aushub Maschinell inkl. Abtransport"

    def test_quantity_edit(self):
        old_xml = _onlv(ULG_AUSCHUB)
        new_xml = _onlv(_ulg("01", "Aushub", _pos("01", "Aushub Maschinell", "300,000")))
        diff = diff_lv(_parse(old_xml), _parse(new_xml))
        assert len(diff.changed) == 1
        change = diff.changed[0]
        assert change.changed_fields == ["quantity"]
        assert change.old.quantity is not None and change.new.quantity is not None
        assert change.new.quantity == change.old.quantity + 50

    def test_unit_and_langtext_edit(self):
        old_xml = _onlv(
            _ulg(
                "01", "Aushub", _pos("01", "Aushub Maschinell", "250,000", langtext="Bodenklasse 5")
            )
        )
        new_xml = _onlv(
            _ulg(
                "01",
                "Aushub",
                _pos("01", "Aushub Maschinell", "250,000", einheit="m2", langtext="Bodenklasse 6"),
            )
        )
        diff = diff_lv(_parse(old_xml), _parse(new_xml))
        assert len(diff.changed) == 1
        assert set(diff.changed[0].changed_fields) == {"unit", "langtext"}

    def test_reordered_change_entries_carry_old_and_new(self):
        old_xml = _onlv(_ulg("01", "A", _pos("01", "Alt", "250,000")))
        new_xml = _onlv(_ulg("01", "A", _pos("01", "Neu", "250,000")))
        diff = diff_lv(_parse(old_xml), _parse(new_xml))
        assert diff.changed[0].old.kurztext == "Alt"
        assert diff.changed[0].new.kurztext == "Neu"
        assert diff.has_changes is True


# ---------------------------------------------------------------------------
# 4. Input validation
# ---------------------------------------------------------------------------


class TestInputValidation:
    def test_non_document_input_raises_type_error(self):
        xml = _onlv(ULG_AUSCHUB)
        tender = _parse(xml)
        with pytest.raises(TypeError):
            diff_lv("kein dokument", tender)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            diff_lv(tender, 42)  # type: ignore[arg-type]
