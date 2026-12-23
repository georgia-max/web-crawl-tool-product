import pytest

from brand_ranking.names import name_key, on_page, signature, words


@pytest.mark.parametrize("a,b,brand", [
    ("Air Force 1 '07", "Nike Air Force 1", "Nike"),
    ("Mind 002 'Black Hyper Crimson'", "Mind 002", "Nike"),
    ("13-inch MacBook Air", "MacBook Air", "Apple"),
    ("iPhone 17 256GB", "Apple iPhone 17", "Apple"),
    ("The Effortless Pants™", "Effortless Pant", "Aritzia"),
    ("iPhone SE (2022)", "iPhone SE", "Apple"),
    ("Super Puff (Black)", "Super Puff", "Aritzia"),
    ("iPhone 17 (256GB)", "iPhone 17", "Apple"),
    ("New Balance 990v6", "990v6", "New Balance"),
    ("Lancôme Génifique", "Genifique", "Lancome"),
])
def test_same_key(a, b, brand):
    assert name_key(a, brand) == name_key(b, brand)


@pytest.mark.parametrize("a,b,brand", [
    ("Pegasus 21", "Pegasus 22", "Nike"),
    ("iPhone 17", "iPhone 17 Pro", "Apple"),
    ("Galaxy S24+", "Galaxy S24", "Samsung"),
    ("Pegasus", "Pegasus 42", "Nike"),
    ("Phone (2)", "Phone (3)", "Nothing"),
    ("AirPods Pro (2nd generation)", "AirPods Pro (3rd generation)", "Apple"),
    ("Vomero (Plus)", "Vomero", "Nike"),
])
def test_different_signature(a, b, brand):
    assert signature(a, brand) != signature(b, brand)


@pytest.mark.parametrize("a,b,brand", [
    ("AF1", "Air Force 1", "Nike"),
    ("Pegasus Plus 2", "Pegasus 2 Plus", "Nike"),
    ("'90s Marlo Hi-Rise Baggy Jean", "Marlo", "Aritzia"),
])
def test_same_signature(a, b, brand):
    assert signature(a, brand) == signature(b, brand)


def test_brand_words_inside_a_product_name_survive():
    assert name_key("New Era Cap", "New Balance") == "new era cap"


def test_on_page_ignores_order_case_plural_and_brand():
    page = set(words("The Ultra 4 is Apple's best Watch. Super Puffs, too."))
    assert on_page("Apple Watch Ultra 4", page, "Apple")
    assert on_page("Super Puff", page, "Aritzia")
    assert not on_page("Watch Ultra 5", page, "Apple")


def test_a_product_name_in_quotes_is_not_a_colourway():
    assert name_key("Nike 'Zegama'", "Nike") == "zegama"
    assert name_key("Nike", "Nike") == ""
