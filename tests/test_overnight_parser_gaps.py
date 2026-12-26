"""Overnight-testing Task 3: parser gap-fill.

Covers edge cases in domains/construction/parser_onlv/parser.py that the
baseline suite left uncovered: the hierarchy walker's error paths and
Bezeichnung fallbacks (missing Nr -> ONLVSchemaError, child-text
Bezeichnung, the legacy "HG" default label), the missing Position Nr
guard, and the missing <Kopf> header error.
"""

from __future__ import annotations

import pytest

from domains.construction.parser_onlv import (
    ONLVFieldError,
    ONLVMalformedError,
    ONLVSchemaError,
    parse_onlv,
)
from spec.contracts.tender import HierarchyLevel


def _onlv(body: str, *, root_attrs: str = 'version="A2063" sprachcode="de"') -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f"<ONLV {root_attrs}>\n"
        "  <Kopf>\n"
        "    <Bezeichnung>Testprojekt</Bezeichnung>\n"
        "    <Auftraggeber>Test AG</Auftraggeber>\n"
        "    <Waehrung>EUR</Waehrung>\n"
        "  </Kopf>\n"
        f"{body}"
        "</ONLV>"
    )


_HG = """  <Hauptgruppen>
    <Hauptgruppe {hg_attrs}>
      <Obergruppen>
        <Obergruppe {og_attrs}>
          <Leistungsgruppen>
            <Leistungsgruppe {lg_attrs}>
              <Unterleistungsgruppen>
                <Unterleistungsgruppe {ulg_attrs}>
                  <Positionen>
                    <Position Nr="01" Positionsart="Grundposition">
                      <Kurztext>Aushub</Kurztext>
                      <Menge>10,000</Menge>
                      <Einheit>m3</Einheit>
                    </Position>
                  </Positionen>
                </Unterleistungsgruppe>
              </Unterleistungsgruppen>
            </Leistungsgruppe>
          </Leistungsgruppen>
        </Obergruppe>
      </Obergruppen>
    </Hauptgruppe>
  </Hauptgruppen>
"""


def _full(
    hg: str = 'Nr="01" Bezeichnung="Hochbau"',
    og: str = 'Nr="01" Bezeichnung="Rohbau"',
    lg: str = 'Nr="01" Bezeichnung="Erdarbeiten"',
    ulg: str = 'Nr="01" Bezeichnung="Aushub"',
) -> str:
    return _onlv(_HG.format(hg_attrs=hg, og_attrs=og, lg_attrs=lg, ulg_attrs=ulg))


class TestHierarchyWalkerEdges:
    def test_missing_group_nr_raises_schema_error(self):
        with pytest.raises(ONLVSchemaError):
            parse_onlv(_full(hg='Bezeichnung="Hochbau"'), source_document_id="doc_1")

    def test_missing_obergruppe_nr_raises_schema_error(self):
        with pytest.raises(ONLVSchemaError):
            parse_onlv(_full(og='Bezeichnung="Rohbau"'), source_document_id="doc_1")

    def test_missing_leistungsgruppe_nr_raises_schema_error(self):
        with pytest.raises(ONLVSchemaError):
            parse_onlv(_full(lg='Bezeichnung="Erdarbeiten"'), source_document_id="doc_1")

    def test_missing_ulg_nr_raises_schema_error(self):
        with pytest.raises(ONLVSchemaError):
            parse_onlv(_full(ulg='Bezeichnung="Aushub"'), source_document_id="doc_1")

    def test_bezeichnung_as_child_text_fallback(self):
        """Group Bezeichnung may live in a child <Bezeichnung> element."""
        xml = _onlv("""  <Hauptgruppen>
    <Hauptgruppe Nr="01" Bezeichnung=" ">
      <Bezeichnung>Hochbau</Bezeichnung>
      <Obergruppen>
        <Obergruppe Nr="01" Bezeichnung="Rohbau">
          <Leistungsgruppen>
            <Leistungsgruppe Nr="01" Bezeichnung="Erdarbeiten">
              <Unterleistungsgruppen>
                <Unterleistungsgruppe Nr="01" Bezeichnung="Aushub">
                  <Positionen>
                    <Position Nr="01" Positionsart="Grundposition">
                      <Kurztext>Aushub</Kurztext>
                      <Menge>10,000</Menge>
                      <Einheit>m3</Einheit>
                    </Position>
                  </Positionen>
                </Unterleistungsgruppe>
              </Unterleistungsgruppen>
            </Leistungsgruppe>
          </Leistungsgruppen>
        </Obergruppe>
      </Obergruppen>
    </Hauptgruppe>
  </Hauptgruppen>
""")
        result = parse_onlv(xml, source_document_id="doc_1")
        names = {n.bezeichnung for n in result.tender.hierarchy.nodes}
        # the blank-attr Hauptgruppe falls back to its child <Bezeichnung>
        assert "Hochbau" in names

    def test_empty_bezeichnung_falls_back_to_hg_label(self):
        """The legacy walker's default label for an unnamed Hauptgruppe."""
        xml = _onlv("""  <Hauptgruppen>
    <Hauptgruppe Nr="01" Bezeichnung="">
      <Obergruppen>
        <Obergruppe Nr="01" Bezeichnung="Rohbau">
          <Leistungsgruppen>
            <Leistungsgruppe Nr="01" Bezeichnung="Erdarbeiten">
              <Unterleistungsgruppen>
                <Unterleistungsgruppe Nr="01" Bezeichnung="Aushub">
                  <Positionen>
                    <Position Nr="01" Positionsart="Grundposition">
                      <Kurztext>Aushub</Kurztext>
                      <Menge>10,000</Menge>
                      <Einheit>m3</Einheit>
                    </Position>
                  </Positionen>
                </Unterleistungsgruppe>
              </Unterleistungsgruppen>
            </Leistungsgruppe>
          </Leistungsgruppen>
        </Obergruppe>
      </Obergruppen>
    </Hauptgruppe>
  </Hauptgruppen>
""")
        result = parse_onlv(xml, source_document_id="doc_1")
        hg_node = next(
            n for n in result.tender.hierarchy.nodes if n.level is HierarchyLevel.HAUPTGRUPPE
        )
        assert hg_node.bezeichnung == "HG"

    def test_position_without_nr_raises_field_error(self):
        xml = _onlv(
            _HG.format(
                hg_attrs='Nr="01" Bezeichnung="Hochbau"',
                og_attrs='Nr="01" Bezeichnung="Rohbau"',
                lg_attrs='Nr="01" Bezeichnung="Erdarbeiten"',
                ulg_attrs='Nr="01" Bezeichnung="Aushub"',
            ).replace('<Position Nr="01"', "<Position")
        )
        with pytest.raises((ONLVFieldError, ONLVSchemaError)):
            parse_onlv(xml, source_document_id="doc_1")

    def test_missing_kopf_raises_schema_error(self):
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<ONLV version="A2063" sprachcode="de">\n'
            "  <Hauptgruppen></Hauptgruppen>\n"
            "</ONLV>"
        )
        with pytest.raises(ONLVSchemaError):
            parse_onlv(xml, source_document_id="doc_1")

    def test_empty_input_raises(self):
        with pytest.raises((ONLVMalformedError, ONLVSchemaError)):
            parse_onlv("", source_document_id="doc_1")

    def test_multiple_positions_all_collected(self):
        xml = _onlv("""  <Hauptgruppen>
    <Hauptgruppe Nr="01" Bezeichnung="Hochbau">
      <Obergruppen>
        <Obergruppe Nr="01" Bezeichnung="Rohbau">
          <Leistungsgruppen>
            <Leistungsgruppe Nr="01" Bezeichnung="Erdarbeiten">
              <Unterleistungsgruppen>
                <Unterleistungsgruppe Nr="01" Bezeichnung="Aushub">
                  <Positionen>
                    <Position Nr="01" Positionsart="Grundposition">
                      <Kurztext>Aushub 1</Kurztext>
                      <Menge>10,000</Menge>
                      <Einheit>m3</Einheit>
                    </Position>
                    <Position Nr="02" Positionsart="Grundposition">
                      <Kurztext>Aushub 2</Kurztext>
                      <Menge>20,000</Menge>
                      <Einheit>m3</Einheit>
                    </Position>
                  </Positionen>
                </Unterleistungsgruppe>
              </Unterleistungsgruppen>
            </Leistungsgruppe>
          </Leistungsgruppen>
        </Obergruppe>
      </Obergruppen>
    </Hauptgruppe>
  </Hauptgruppen>
""")
        result = parse_onlv(xml, source_document_id="doc_1")
        assert len(result.tender.positions) == 2
        assert len(result.tender.hierarchy.nodes) == 4
