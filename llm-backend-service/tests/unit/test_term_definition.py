from app.rag.term_definition import extract_term_definition


def test_extracts_product_definition_from_glossary_table() -> None:
    context = """
| 术语 | 标准口径 | 说明 |
|---|---|---|
| BCL | Buyer Cash Loan | 业务产品口径之一。 |
"""

    definition = extract_term_definition("BCL是什么", context)

    assert definition is not None
    assert definition.answer == "BCL 是 Buyer Cash Loan，属于催收业务的一个产品口径。"

    compressed = extract_term_definition("BCL", context)
    assert compressed is not None
    assert compressed.answer == definition.answer


def test_ignores_unrelated_question_or_term() -> None:
    context = "| BCL | Buyer Cash Loan | 业务产品口径之一。 |"

    assert extract_term_definition("请总结这份文档", context) is None
    assert extract_term_definition("SPL是什么", context) is None
