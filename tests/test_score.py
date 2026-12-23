from benchmark.score import Answers, Score, score

ANSWERS = Answers.model_validate(
    {
        "brand": "Nike",
        "lines": [
            {"name": "Air Force 1", "spellings": ["AF1"]},
            {"name": "Pegasus 42", "spellings": []},
        ],
        "pages": {"a": ["Air Force 1", "Pegasus 42"], "b": ["Air Force 1"], "c": []},
    }
)
AF1, PEGASUS = ("Air Force 1", "AF1"), ("Pegasus 42", "Pegasus 42")


def test_perfect_result():
    returned = {"a": [AF1, PEGASUS], "b": [AF1], "c": []}
    assert score(ANSWERS, returned) == Score(expected=3, found=3, returned=3, correct=3)


def test_missing_line_lowers_found_only():
    returned = {"a": [AF1], "b": [AF1]}
    assert score(ANSWERS, returned) == Score(expected=3, found=2, returned=2, correct=2)


def test_wrong_name_lowers_correct_only():
    returned = {"a": [AF1, PEGASUS], "b": [AF1], "c": [("Dri-FIT", "Dri-FIT")]}
    assert score(ANSWERS, returned) == Score(expected=3, found=3, returned=4, correct=3)


def test_product_on_the_wrong_page_is_not_correct():
    returned = {"a": [AF1, PEGASUS], "b": [AF1, PEGASUS]}
    assert score(ANSWERS, returned) == Score(expected=3, found=3, returned=4, correct=3)


def test_split_line_counts_once():
    returned = {"a": [("AF1", "AF1"), PEGASUS], "b": [("Air Force 1", "Air Force 1")]}
    assert score(ANSWERS, returned) == Score(expected=3, found=2, returned=3, correct=2)


def test_line_with_an_unlisted_name_is_matched_by_the_name_on_the_page():
    returned = {"a": [("Air Force 1 Shoe", "AF1"), PEGASUS], "b": [AF1]}
    assert score(ANSWERS, returned).returned == 3
