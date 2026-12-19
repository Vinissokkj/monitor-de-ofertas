import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from parser import ParsedOffer, extract_offers  # noqa: E402


def one(text: str) -> ParsedOffer:
    offers = extract_offers(text)
    assert len(offers) == 1, offers
    return offers[0]


def test_simple_promobit_style():
    o = one(
        "🔥 Smart TV LG 50\" 4K UHD ThinQ AI\n\n"
        "💰 R$ 1.999,90\n\n"
        "🔗 https://promobit.com.br/oferta/smart-tv-lg-50-123"
    )
    assert o.title == 'Smart TV LG 50" 4K UHD ThinQ AI'
    assert o.price == 1999.90
    assert o.link == "https://promobit.com.br/oferta/smart-tv-lg-50-123"


def test_de_por_takes_lower_por_price():
    o = one("**Air Fryer Mondial 4L Family**\nDe R$ 399,90 por R$ 249,90\nhttps://amzn.to/abc")
    assert o.title == "Air Fryer Mondial 4L Family"
    assert o.price == 249.90


def test_de_por_on_separate_lines():
    o = one("Cadeira Gamer ThunderX3\n~De: R$ 1.200~\nPor: R$ 899\nhttps://mercadolivre.com/x")
    assert o.price == 899.0


def test_price_without_space_and_cents():
    o = one("Mouse Logitech G203 R$1299\nhttps://a.co/1")
    assert o.price == 1299.0
    assert o.title == "Mouse Logitech G203"


def test_price_with_cents_only_comma():
    assert one("Kit 3 Cuecas Boxer Puma por R$ 49,90").price == 49.90


def test_installments_ignored():
    o = one(
        "📱 Samsung Galaxy S24 256GB\n"
        "💳 R$ 3.299 à vista\n"
        "ou 10x de R$ 349,90 sem juros\n"
        "https://magalu.com/s24"
    )
    assert o.price == 3299.0
    assert o.title == "Samsung Galaxy S24 256GB"


def test_only_installments_skipped():
    assert extract_offers("Notebook Dell Inspiron\nEm até 12x de R$ 299,90\nhttps://dell.com") == []


def test_pix_price_is_lowest():
    o = one(
        "🚨 BAIXOU! 🚨\n\n"
        "Console PlayStation 5 Slim Digital\n\n"
        "💵 R$ 3.599,00 no cartão\n"
        "⚡ R$ 3.419,05 no pix\n\n"
        "👉 https://www.kabum.com.br/produto/ps5"
    )
    assert o.title == "Console PlayStation 5 Slim Digital"
    assert o.price == 3419.05
    assert o.link == "https://www.kabum.com.br/produto/ps5"


def test_coupon_values_ignored():
    o = one(
        "Fone Bluetooth JBL Tune 520BT\n"
        "🎟️ Cupom: JBL20 (R$ 20 OFF em compras acima de R$ 199)\n"
        "✅ Preço final: R$ 219,00\n"
        "https://shopee.com.br/jbl"
    )
    assert o.price == 219.0
    assert o.title == "Fone Bluetooth JBL Tune 520BT"


def test_por_inline_title_with_price():
    o = one("🔥 Kindle 11ª Geração 16GB por R$ 449 🔥\nhttps://amzn.to/kindle")
    assert o.title == "Kindle 11ª Geração 16GB"
    assert o.price == 449.0


def test_header_line_skipped_for_title():
    o = one("⚡ OFERTA RELÂMPAGO ⚡\nCafeteira Nespresso Essenza Mini\nR$ 399\nhttps://x.com/a")
    assert o.title == "Cafeteira Nespresso Essenza Mini"


def test_no_price_returns_empty():
    assert extract_offers("Bom dia pessoal! Hoje tem muita oferta, fiquem ligados 👀") == []


def test_absurd_prices_ignored():
    assert extract_offers("Iate de luxo R$ 5.000.000,00") == []
    assert extract_offers("Brinde grátis R$ 0,00") == []


def test_multiple_products_by_lines():
    offers = extract_offers(
        "🛒 ACHADINHOS DO DIA\n\n"
        "• Garrafa Térmica Stanley 1L - R$ 299,90\n"
        "• Mochila Samsonite Ziper - R$ 189\n"
        "• Squeeze Tupperware 500ml - R$ 39,90\n"
    )
    assert [(o.title, o.price) for o in offers] == [
        ("Garrafa Térmica Stanley 1L", 299.90),
        ("Mochila Samsonite Ziper", 189.0),
        ("Squeeze Tupperware 500ml", 39.90),
    ]


def test_multiple_products_by_blocks_with_own_links():
    offers = extract_offers(
        "📱 iPhone 15 128GB\n💰 R$ 4.999\n🔗 https://a.co/iphone\n\n"
        "🎧 AirPods Pro 2ª geração\n💰 De R$ 2.199 por R$ 1.499\n🔗 https://a.co/airpods"
    )
    assert len(offers) == 2
    assert (offers[0].title, offers[0].price, offers[0].link) == (
        "iPhone 15 128GB", 4999.0, "https://a.co/iphone")
    assert (offers[1].title, offers[1].price, offers[1].link) == (
        "AirPods Pro 2ª geração", 1499.0, "https://a.co/airpods")


def test_single_product_split_in_blocks_is_one_offer():
    o = one(
        "Fritadeira Elétrica Philips Walita\n\n"
        "De R$ 599 por R$ 379\n\n"
        "No pix: R$ 360,05\n\n"
        "https://pelando.com.br/d/abc"
    )
    assert o.price == 360.05
    assert o.title == "Fritadeira Elétrica Philips Walita"


def test_markdown_link_and_asterisks():
    o = one("**[Monitor LG UltraGear 27\"](https://lg.com/m)**\n**R$ 1.149,99** à vista")
    assert o.title == 'Monitor LG UltraGear 27"'
    assert o.price == 1149.99
    assert o.link == "https://lg.com/m"


def test_a_partir_de_is_valid_price():
    assert one("Tênis Nike Revolution 7 a partir de R$ 199,99").price == 199.99


def test_decimal_with_dot():
    assert one("Pilhas Duracell AA 16un R$ 59.90").price == 59.90


@pytest.mark.parametrize("text", ["", "R$", "só link https://x.com"])
def test_garbage(text):
    assert extract_offers(text) == []


# ---------------------------------------------------------------- título por pontuação
def test_hook_line_skipped_samsung_s25():
    o = one(
        "ESSE ACHADO TÁ VALENDO MUITO 📱\n"
        "nem que seja de você pra você\n\n"
        "Samsung Galaxy S25 Ultra 5G 256GB 12GB RAM\n\n"
        "💵 R$ 4.498 no Pix\n"
        "🎟️ Resgate o cupom: INFLU300\n"
        "👉 https://magazineluiza.onelink.me/abc"
    )
    assert o.title == "Samsung Galaxy S25 Ultra 5G 256GB 12GB RAM"
    assert o.price == 4498.0
    assert o.link == "https://magazineluiza.onelink.me/abc"


def test_hook_line_skipped_s25_fe_with_de_por():
    o = one(
        "SE COMPORTA DIREITINHO QUE ESSE NATAL VEM CELULAR NOVO 📱\n\n"
        "Samsung Galaxy S25 FE 5G 128GB 8GB Câmera Tripla Jet Black\n\n"
        "💵 De R$ 4.999 por R$ 2.699 (-46%) em 10x sem juros\n"
        "🎟️ Resgate o cupom: PROMOTEC\n\n"
        "👉 https://meli.la/abc"
    )
    assert o.title == "Samsung Galaxy S25 FE 5G 128GB 8GB Câmera Tripla Jet Black"
    assert o.price == 2699.0


@pytest.mark.parametrize("hook, product", [
    ("VAI TE ACOMPANHAR EM TUDO 💼", "Bolsa Esportiva Challenger Pequena Puma"),
    ("CORRE QUE ESSE PREÇO NÃO DURA 🧴", "Perfume CK IN2U EDT Feminino 100ml Calvin Klein"),
    ("O MICRO-ONDAS PODE DESCANSAR 🍳", "Pipoqueira Brinox Ceramic Life Nevada 4,2L"),
    ("VOCÊ VAI APOSENTAR O CELULAR VELHO!", "Galaxy A27 5G 6GB 128GB - Preto"),
    ("RELÓGIO DE PATRÃO ⌚", "Smartwatch FoxBox"),
    ("CUPOM FRESQUINHO PRA PARAR DE TRABALHAR TORTO 🪑",
     "Cadeira de escritório Ergonômica Luvinco B100"),
])
def test_hook_lines_lose_to_product_line(hook, product):
    o = one(f"{hook}\n\n{product}\n\n💵 De R$ 329 por R$ 232 (-29%)\n"
            "🎟️ Resgate o cupom FASHION\n\n👉 https://meli.la/x")
    assert o.title == product
    assert o.price == 232.0


def test_hook_with_subtitle_and_store_line():
    o = one(
        "SHORTS 2 EM 1 PRA TREINAR SEM PREOCUPAÇÃO\n"
        "várias opções de cores\n\n"
        "Kit 4 Shorts 2 em 1 Dry Compressão (P ao GG)\n"
        "Mercado Livre\n\n"
        "Por R$ 78\n\n"
        "Loja Verificada no ML\nhttps://meli.la/exemplo1"
    )
    assert o.title == "Kit 4 Shorts 2 em 1 Dry Compressão (P ao GG)"
    assert o.price == 78.0


def test_box_emoji_title_wins_over_description_dump():
    o = one(
        "📦 ESTOJO DE CANETAS ESFEROGRÁFICA YOLO COM 10 UNIDADES - CIS\n\n"
        "Caneta esferográfica | Ponta agulha 0.7mm | Escrita suave | Cores intensas\n\n"
        "❌ De: R$ 34,93\n🔥 Por: R$ 19,70\n📉 43% OFF\n\n"
        "✅ LINK: https://www.amazon.com.br/dp/B0BQZ7G7Q9\n\n(ANÚNCIO)"
    )
    assert o.title == "ESTOJO DE CANETAS ESFEROGRÁFICA YOLO COM 10 UNIDADES - CIS"
    assert o.price == 19.70


def test_unit_price_cada_ignored_when_total_exists():
    o = one(
        "TRÊS PEITAS NOVAS PRO SEU GUARDA-ROUPA 👕\n\n"
        "Kit com 3 Camisetas Algodão Polo Wear\n\n"
        "💵 De R$ 179 por R$ 86 (-52%) (R$ 27 cada)\n"
        "👉 https://meli.la/exemplo2"
    )
    assert o.title == "Kit com 3 Camisetas Algodão Polo Wear"
    assert o.price == 86.0


def test_unit_price_used_when_only_price():
    assert one("Sabonete Dove Original 90g R$ 3,99 cada").price == 3.99


def test_variant_lines_get_header_name():
    offers = extract_offers(
        "NO NATAL SEMPRE TEM UM PARENTE COM 1% DE BATERIA\n"
        "agora você já sabe o que dar pra ele\n\n"
        "🔋 Powerbank Samsung Carregador Portátil\n\n"
        "💵 20.000mAh 45W: R$ 206 em até 6x sem juros\n"
        "https://meli.la/a\n"
        "💵 10.000mAh 25W: R$ 125 em até 4x sem juros\n"
        "https://meli.la/b\n"
    )
    assert [(o.title, o.price, o.link) for o in offers] == [
        ("Powerbank Samsung Carregador Portátil 20.000mAh 45W", 206.0, "https://meli.la/a"),
        ("Powerbank Samsung Carregador Portátil 10.000mAh 25W", 125.0, "https://meli.la/b"),
    ]


# ---------------------------------------------------------------- preço sem "R$"
@pytest.mark.parametrize("price_line, expected", [
    ("💰 199,90", 199.90),
    ("Por: 4.498,00", 4498.0),
    ("por 4498 no pix", 4498.0),
    ("💵 1.299 em 10x sem juros", 1299.0),
    ("Preço: 89,90", 89.90),
    ("De 109,99 por 56", 56.0),
])
def test_price_without_currency_symbol_with_cue(price_line, expected):
    o = one(f"Fone JBL Tune 520BT Bluetooth\n{price_line}\nhttps://a.co/x")
    assert o.title == "Fone JBL Tune 520BT Bluetooth"
    assert o.price == expected


@pytest.mark.parametrize("text", [
    "Árvore de Natal 1,50m Pinheiro Verde 500 Galhos\nhttps://a.co/x",
    "🔥 Cama Box Casal 1,38 X 1,88 Reforçada\nhttps://a.co/x",
    "Powerbank Samsung 10.000mAh 25W\nhttps://a.co/x",
    "Smart TV 50 polegadas 4K, 2.000 avaliações\nhttps://a.co/x",
])
def test_numbers_without_currency_or_cue_are_not_prices(text):
    assert extract_offers(text) == []


def test_r_dollar_variants():
    assert one("Monitor LG 24 polegadas R$4.498\nhttps://a.co/x").price == 4498.0
    assert one("Monitor LG 24 polegadas R$ 1.299 em 10x\nhttps://a.co/x").price == 1299.0
    assert one("Monitor LG 24 polegadas R$ 899,90\nhttps://a.co/x").price == 899.90


def test_product_block_for_search():
    from parser import product_block
    text = ("ESSE ACHADO TÁ VALENDO MUITO 📱\nnem que seja de você pra você\n\n"
            "Samsung Galaxy S25 Ultra 5G 256GB 12GB RAM\n\n💵 R$ 4.498 no Pix\n"
            "👉 https://magazineluiza.onelink.me/abc\nCupom lá embaixo s9999")
    block = product_block(text)
    assert "Samsung Galaxy S25 Ultra" in block and "ESSE ACHADO" in block
    assert "4.498" not in block and "https" not in block and "s9999" not in block
