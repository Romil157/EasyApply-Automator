"""Regression tests for Round 2 SDUI radio option extraction, validation guards, and QA rules."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from selenium.webdriver.common.by import By

from easy_apply_automator.qa.auto_answer import AutoAnswer
from easy_apply_automator.services.question_service import QuestionService


def _make_sdui_radio(option_text: str, question_aria: str, rid: str = "_r_1l_") -> tuple[MagicMock, MagicMock]:
    """Mocks LinkedIn SDUI radio where <label> is empty and option text sits in sibling <div><p>...</p></div>."""
    empty_label = MagicMock()
    empty_label.text = ""

    sibling_p = MagicMock()
    sibling_p.text = option_text

    radio = MagicMock()
    radio.get_attribute.side_effect = lambda attr: {
        "id": rid,
        "value": "on",
        "aria-label": question_aria,
        "type": "radio",
    }.get(attr)

    def radio_find_elements(by, query):
        if by == By.XPATH and "following-sibling::div//p" in query:
            return [sibling_p]
        return []

    radio.find_elements.side_effect = radio_find_elements

    field = MagicMock()
    field.find_element.side_effect = lambda by, sel: empty_label if f"label[for='{rid}']" in sel else MagicMock(text="")
    return field, radio


class TestSDUIRadioExtraction:
    def test_get_radio_option_text_reads_sibling_p_when_label_empty(self):
        field, radio = _make_sdui_radio("Yes", "Do you have hands-on SAP BW/4HANA experience?")
        assert QuestionService.get_radio_option_text(field, radio) == "Yes"

    def test_radio_matches_answer_on_sdui_radio(self):
        svc = QuestionService.__new__(QuestionService)
        field_yes, radio_yes = _make_sdui_radio("Yes", "Do you have practical experience with SAP Datasphere?")
        field_no, radio_no = _make_sdui_radio("No", "Do you have practical experience with SAP Datasphere?", rid="_r_1m_")
        assert svc.radio_matches_answer(field_yes, radio_yes, "Yes") is True
        assert svc.radio_matches_answer(field_no, radio_no, "Yes") is False
        assert svc.radio_matches_answer(field_no, radio_no, "No") is True


class TestValidationErrorGuards:
    def test_clean_question_text_rejects_invalid_input(self):
        assert QuestionService.clean_question_text("Invalid input") == ""
        assert QuestionService.clean_question_text("Please enter a valid number") == ""
        assert QuestionService.clean_question_text("This field is required") == ""

    def test_get_field_question_text_skips_invalid_input_line(self):
        svc = QuestionService.__new__(QuestionService)
        field = MagicMock()
        field.get_attribute.return_value = ""
        field.text = "Invalid input\nExpected yearly salary (CTC) in INR*"
        field.find_elements.return_value = []
        assert "Expected yearly salary" in svc.get_field_question_text(field)


class TestNoticeAndSalaryNormalization:
    def test_normalize_notice_period_in_days_converts_immediately_to_zero(self):
        svc = QuestionService.__new__(QuestionService)
        svc.bot = MagicMock()
        svc.bot.salary = ""
        assert svc.normalize_text_answer("Please enter your notice period in days*", "Immediately") == "0"

    def test_normalize_empty_current_and_expected_salary(self):
        svc = QuestionService.__new__(QuestionService)
        svc.bot = MagicMock()
        svc.bot.salary = ""
        assert svc.normalize_text_answer("Current yearly salary (CTC) in INR", "") == "300000"
        assert svc.normalize_text_answer("Expected yearly salary (CTC) in INR", "") == "600000"


class TestAutoAnswerGuardsAndYAML:
    def test_persist_learned_rule_rejects_invalid_input_and_single_generic_words(self):
        aa = AutoAnswer(
            qa_file=None,
            ans_yaml_path=None,
            salary="",
            hourly_rate="",
            answers={},
            log=MagicMock(),
        )
        aa.cfg = {"rules": []}
        aa._persist_learned_rule("Invalid input", "No")
        aa._persist_learned_rule("year", "1")
        aa._persist_learned_rule("city", "Mumbai")
        assert aa.cfg["rules"] == []

    def test_yaml_salary_notice_and_looking_for_rules(self):
        aa = AutoAnswer(
            qa_file=None,
            ans_yaml_path=Path("questions_answers.yaml"),
            salary="",
            hourly_rate="",
            answers={},
            log=MagicMock(),
        )
        assert aa.ans_question("Current yearly salary (CTC) in INR, as a full amount. Example: 200000") == "300000"
        assert aa.ans_question("Expected yearly salary (CTC) in INR, as a full amount. Example: 350000") == "600000"
        assert aa.ans_question("How much is your current compensation on the fixed side?") == "300000"
        assert aa.ans_question("What is the expected in-hand salary?") == "600000"
        assert aa.ans_question("Please enter your notice period in days") == "0"
        assert "internship" not in aa.ans_question("We are looking for immediate to 30 days; can you join within this duration?*").lower()
