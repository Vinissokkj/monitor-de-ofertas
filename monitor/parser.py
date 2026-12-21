"""Extração de ofertas (título, preço, link) de mensagens de grupos/canais de promoções.

Heurísticas para mensagens no estilo Promobit/Pelando/"canal de ofertas":
- preço = menor preço "válido" (ignora preço antigo "De R$", parcelas "10x de R$",
  valores de cupom/desconto/frete/cashback e compra mínima);
- título = linha descritiva com maior pontuação (ver _score_title): penaliza "ganchos"
  de marketing (CAIXA ALTA, "corre", "achado", "pra você"...), linhas de cupom/frete/loja e
  descrições longas com "|"; favorece marcas, nomes de produto, modelos (S25, 256GB, 5G)
  e linhas com 📦/🛒/➡️;
- preço sem "R$" ("💰 199,90", "Por: 4.498,00") só é aceito se a mensagem não tem nenhum
  "R$" e a linha tem um indicador de preço (💰💵🤑🔥, "por", "preço", "valor", "pix");
- link = primeira URL http(s);
- várias ofertas quando a mensagem lista vários produtos, cada um com seu preço.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from monitor.text_utils import normalize

# Aumente ao mudar heurísticas: na próxima inicialização, db reprocessa os títulos
# das ofertas guardadas (db._migrate / db.reparse_offers).
PARSER_VERSION = 2

MIN_PRICE = 0.0
MAX_PRICE = 1_000_000.0
MAX_TITLE_LEN = 200


@dataclass
class ParsedOffer:
    title: str
    price: float
    link: str | None


# ------------------------------------------------------------------ regexes
PRICE_RE = re.compile(
    r"R\s?\$\s*(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)(?![\d])",
    re.IGNORECASE,
)
# Preço sem "R$" (só usado quando a mensagem não tem nenhum "R$"): formato BR com milhar
# ou centavos ("4.498", "199,90", "1.299,00"), ou inteiro logo após "por:"/"preço:"/💰.
BARE_PRICE_RE = re.compile(
    r"(?<![\w.,/$])(\d{1,3}(?:\.\d{3})+(?:,\d{2})?|\d{1,6},\d{2})(?![\d.,]*\d)"
    r"|(?:(?<![a-z])(?:por|pre[cç]o|valor)\s*:?\s*|[💰💵🤑💲💸]\s*)(\d{2,6})(?![\d.,]*\d)",
    re.IGNORECASE,
)
_BARE_CUE_RE = re.compile(r"[💰💵🤑💲💸🔥]|(?<![a-z])(?:por|pre[cç]o|valor|pix)(?![a-z])", re.IGNORECASE)
# Unidade logo depois do número => medida, não preço ("1,50m", "2,40x2,20", "8,99 mm")
_BARE_UNIT_AFTER = re.compile(
    r"^\s*(?:%|x|m\b|mm|cm|km|kg|g\b|mg|ml|l\b|lts?\b|litros?|gb|tb|mb|mah|w\b|v\b|hz|"
    r"pol|\"|''|m²|un\b|unid|pa\b|btu|rpm|dias?|horas?|anos?|meses|cores|pe[cç]as|metros?)",
    re.IGNORECASE,
)
URL_RE = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
MD_LINK_RE = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")

# Contexto imediatamente ANTES do "R$" (texto já em minúsculas, mesma linha)
_INSTALLMENT_BEFORE = re.compile(
    r"(?:\d{1,2}\s*x\s*(?:sem\s+juros\s*)?(?:de\s*)?:?|parcelas?\s*(?:de\s*)?:?)\s*$"
)
_SKIP_BEFORE = re.compile(
    r"(?:frete|cashback|economi[a-z]*|desconto|cupom|off|ganhe|cr[eé]dito|"
    r"acima\s+de|compras?\s+(?:de|acima\s+de)|m[ií]nimo(?:\s+de)?|"
    r"pedidos?\s+(?:de|acima\s+de)|gastando)\s*:?\s*(?:de\s*)?$"
)
_OLD_BEFORE = re.compile(r"(?:(?<![a-z])(?:de|era|antes|do)\s*:?|~+)\s*~*\s*$")
_FROM_BEFORE = re.compile(r"a\s+partir\s+de\s*:?\s*$")
# Contexto imediatamente DEPOIS do número
_SKIP_AFTER = re.compile(
    r"^\s*(?:off\b|de\s+(?:desconto|cashback|economia|frete|cr[eé]dito)|em\s+cupom|"
    r"/\s*m[eê]s|por\s+m[eê]s|mensais|de\s+volta)",
    re.IGNORECASE,
)
# Preço unitário ("(R$ 27 cada)"): só usado se a mensagem não tiver outro preço
_UNIT_AFTER = re.compile(r"^\s*(?:cada\b|/\s*(?:un|unid|unidade)\b|a\s+unidade|por\s+unidade)",
                         re.IGNORECASE)

# Palavras que não descrevem produto (normalizadas, sem acento)
STOPWORDS = frozenset("""
por de do da dos das no na nos nas em e ou a o as os com sem so apenas somente
preco precos valor pix vista boleto cartao credito debito juros parcelado parcelas parcela
cupom cupons codigo desconto descontos off frete gratis gratuito app aplicativo site loja
link links aqui compre comprar clique acesse oferta ofertas promo promocao promocoes baixou
relampago imperdivel corre corram urgente achadinho achadinhos hoje agora ate mais menos
r rs x para pra pelo pela ficou fica sai saindo final usando use usar aplicar aplique resgate
resgatar cashback era antes partir acima minimo economize economia unidade cada total
vendido entregue envio full prime ativar ative pague pagando paga baixa baixo menor historico
super mega bug precinho barato barata tudo ai la ja voce sua seu seus suas meu minha
""".split())

_SKIP_TITLE_PREFIXES = (
    "cupom", "codigo", "link", "compre", "frete", "http", "parcel", "ou ", "em ate",
    "vendido", "entrega", "via ", "fonte", "grupo", "canal", "participe", "entre no",
    "siga", "use o", "use ", "aplique", "resgate", "ative", "cashback", "valido",
    "promocao valida", "lembrando", "obs",
)
_TRAILING_CONNECTORS = re.compile(
    r"(?:[\s\-–—|:,.;/]+|\b(?:por|de|apenas|so|só|a partir de|ou|sai|saindo|pague|"
    r"ficou|fica|preco|preço|valor|no pix|à vista|a vista|com cupom)\b)+$",
    re.IGNORECASE,
)


# ------------------------------------------------------------------ helpers
def _parse_number(raw: str) -> float | None:
    if "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", raw):
        raw = raw.replace(".", "")
    try:
        return float(raw)
    except ValueError:
        return None


def _is_valid_context(before: str, after: str) -> bool:
    """Decide se o preço é o preço da oferta, olhando o texto ao redor."""
    before = before.lower()
    if _INSTALLMENT_BEFORE.search(before) or _SKIP_BEFORE.search(before):
        return False
    if _SKIP_AFTER.search(after):
        return False
    if _FROM_BEFORE.search(before):
        return True
    return not _OLD_BEFORE.search(before)


def _line_prices(line: str, bare: bool = False) -> tuple[list[float], list[float]]:
    """(preços válidos, preços unitários "R$ 27 cada") de uma linha.

    bare=True: procura também preços sem "R$" (só se a linha tem indicador de preço)."""
    prices: list[float] = []
    unit: list[float] = []
    matches = [(m, m.group(1)) for m in PRICE_RE.finditer(line)]
    if not matches and bare and _BARE_CUE_RE.search(line):
        for m in BARE_PRICE_RE.finditer(line):
            if _BARE_UNIT_AFTER.match(line[m.end():]):
                continue
            matches.append((m, m.group(1) or m.group(2)))
    for m, raw in matches:
        value = _parse_number(raw)
        if value is None or not (MIN_PRICE < value <= MAX_PRICE):
            continue
        after = line[m.end():]
        if _is_valid_context(line[: m.start()], after):
            (unit if _UNIT_AFTER.match(after.lstrip(" )")) else prices).append(value)
    return prices, unit


def line_prices(line: str, bare: bool = False) -> list[float]:
    """Preços válidos de oferta encontrados numa linha (sem os preços unitários)."""
    return _line_prices(line, bare)[0]


def _lines_prices(lines: list[str], bare: bool = False) -> list[float]:
    """Preços das linhas; preços unitários ("R$ 27 cada") só se não houver outro."""
    prices: list[float] = []
    unit: list[float] = []
    for line in lines:
        p, u = _line_prices(line, bare)
        prices += p
        unit += u
    return prices or unit


class _DropEmoji(dict):
    """Tabela para str.translate: remove emojis/símbolos/invisíveis (categorias So, Sk,
    Cs, Co, Cn, Cf e seletores de variação). Cada caractere é classificado uma vez."""

    def __missing__(self, code: int):
        ch = chr(code)
        drop = ch in "️︎‍⃣" or unicodedata.category(ch) in ("So", "Sk", "Cs", "Co", "Cn", "Cf")
        value = None if drop else code
        self[code] = value
        return value


_DROP_EMOJI = _DropEmoji()


def strip_emojis(text: str) -> str:
    return text.translate(_DROP_EMOJI)


_MARKUP_RE = re.compile(r"[*_~`#>•▪►▶➡→✓✔|]+")
_LEADING_PUNCT_RE = re.compile(r"^\s*[-–—:.,]+\s*")
_SPACES_RE = re.compile(r"\s+")


def _clean_line(line: str) -> str:
    line = MD_LINK_RE.sub(r"\1", line)
    line = URL_RE.sub(" ", line)
    line = strip_emojis(line)
    line = _MARKUP_RE.sub(" ", line)
    line = _LEADING_PUNCT_RE.sub("", line)
    return _SPACES_RE.sub(" ", line).strip()


def is_descriptive(text: str) -> bool:
    """True se o texto tem ao menos uma palavra que descreve um produto."""
    for word in normalize(text).split():
        if word in STOPWORDS:
            continue
        if any(c.isalpha() for c in word) and len(word) >= 2:
            return True
    return False


def _strip_trailing_connectors(text: str) -> str:
    prev = None
    while prev != text:
        prev = text
        text = _TRAILING_CONNECTORS.sub("", text).strip()
    return text


def title_from_line(line: str) -> str | None:
    """Título de produto a partir de uma linha, ou None se a linha não serve."""
    cleaned = _clean_line(line)
    if not cleaned:
        return None
    norm = normalize(cleaned)
    if not norm or norm.startswith(_SKIP_TITLE_PREFIXES):
        return None
    m = PRICE_RE.search(cleaned)
    if m:
        prefix = _strip_trailing_connectors(cleaned[: m.start()])
        if is_descriptive(prefix):
            cleaned = prefix
        else:
            cleaned = _strip_trailing_connectors(PRICE_RE.sub(" ", cleaned))
            cleaned = re.sub(r"^\s*[-–—:.,]+\s*|\s+", " ", cleaned).strip(" -–—:,")
    if not is_descriptive(cleaned):
        return None
    return cleaned[:MAX_TITLE_LEN].strip()


def first_link(text: str) -> str | None:
    m = URL_RE.search(text)
    return m.group(0).rstrip(").,;!]*_") if m else None


# ------------------------------------------------------------------ pontuação do título
# Marcas (normalizadas). Uma palavra basta para pontuar.
_BRANDS = frozenset("""
samsung galaxy apple iphone ipad macbook airpods xiaomi redmi poco motorola moto lg sony
philips walita mondial britania electrolux brastemp consul dell lenovo asus acer hp jbl
logitech nike adidas puma mizuno olympikus fila multilaser positivo intelbras tplink amazon
kindle echo alexa nintendo switch playstation ps4 ps5 xbox huawei realme oneplus google pixel
nespresso oster arno tramontina karcher wap bosch makita dewalt stanley garmin lacoste
reebok asics havaianas tefal panasonic aoc acer msi gigabyte kingston sandisk corsair
hyperx redragon razer haylou qcy anker baseus ugreen edifier tcl semp philco hisense
electrolux midea gree springer fischer cadence lenoxx elgin esmaltec ninja wmf rowenta
dyson wahl gama taiff babyliss oral colgate nivea dove loreal natura boticario eudora
avon granado vult maybelline lancome dior chanel carolina herrera paco rabanne lattafa
heineken brahma ambev nestle lacta garoto hersheys ferrero italac piracanjuba ninho
tp link kabum pichau galax zotac nvidia geforce rtx gtx radeon ryzen intel core amd
casio orient technos mormaii seiko fossil invicta chilli beans rayban oakley tommy
hilfiger levis colcci hering reserva calvin klein jbl beats bose sennheiser shure
lego hasbro mattel barbie hot wheels funko tupperware electrolux eletrolux black decker
vonder tramontina worx wd seagate crucial xpg adata lexar netac kodak canon nikon gopro
dji insta360 roku chromecast firetv fire tv mi band amazfit apple watch
""".split())
# Nomes de produto (normalizados)
_PRODUCT_NOUNS = frozenset("""
smartphone celular notebook laptop monitor tv televisao smart fone fones headset headphone
earbuds mouse teclado cadeira mesa air fryer fritadeira geladeira refrigerador freezer
fogao cooktop forno microondas micro ondas liquidificador batedeira cafeteira chaleira
aspirador robo ventilador ar condicionado lavadora secadora maquina lava loucas ssd hd
hdd memoria ram pendrive cartao tablet console controle joystick jogo game perfume tenis
sapato sandalia chinelo camiseta camisa calca bermuda short shorts vestido jaqueta moletom
blusa meia meias cueca calcinha sutia mochila bolsa mala carteira relogio smartwatch
pulseira oculos kit conjunto jogo panela panelas frigideira faqueiro talheres copo garrafa
termica squeeze toalha lencol edredom travesseiro colchao cama sofa tapete cortina
luminaria lampada impressora roteador repetidor camera webcam microfone caixa som soundbar
carregador cabo powerbank bateria pilha pilhas capinha pelicula suporte furadeira
parafusadeira serra ferramentas jogo whey creatina suplemento shampoo condicionador
sabonete desodorante protetor hidratante creme escova barbeador secador chapinha
prancha modelador cerveja vinho whisky vodka gin cafe capsula capsulas chocolate leite
fralda fraldas racao areia brinquedo boneca livro processador placa video gabinete fonte
nobreak estabilizador purificador bebedouro filtro escrivaninha estante armario guarda
roupa churrasqueira grill sanduicheira torradeira pipoqueira mixer processador espremedor
""".split())
# Ganchos de marketing (normalizados). Cada um penaliza a linha.
_HOOK_WORDS = frozenset("""
achado achadinho achadao corre corram baixou promo promocao oferta ofertas imperdivel valendo
olha troca natal friday aproveita aproveite garanta bora vem vai voce vc voces sua seu suas seus
pra nunca aqui esse essa isso esses essas chegou hora agora hoje urgente socorro gente
alerta cupom preco precinho barato barata queima estoque acabou acaba dica top melhor
""".split())
_STORE_LINES = frozenset((
    "mercado livre", "amazon", "shopee", "magalu", "magazine luiza", "aliexpress", "kabum",
    "americanas", "casas bahia", "netshoes", "loja oficial", "loja verificada",
))
_NOISE_WORDS = re.compile(
    r"\b(?:cupom|cupons|pix|frete|anuncio|resgate|resgatar|link|compre|parcel\w*|juros|moedas|"
    r"loja\s+(?:oficial|verificada)|vendido|entrega|estoque|grupo|grupos|alertas?)\b"
)
_MODEL_TOKEN = re.compile(r"\b(?=[a-z]*\d)(?=\d*[a-z])[a-z0-9]{2,}\b")
_UNIT_TOKEN = re.compile(
    r"\b\d+(?:[.,]\d+)?\s?(?:gb|tb|mb|mah|w|v|ml|l|lt|litros?|kg|g|mm|cm|m|pol|polegadas|hz|mp|"
    r"un|unidades|pcs|pecas|btus?)\b")
_LEAD_PRODUCT_EMOJI = ("📦", "🛒", "➡")


def _score_title(raw_line: str, title: str, index: int) -> float:
    """Quanto a linha parece o nome do produto (maior = melhor)."""
    norm = normalize(title)
    words = norm.split()
    padded = f" {norm} "
    score = -0.25 * index  # empate: a linha mais acima ganha
    lead = raw_line.lstrip()
    if lead.startswith(_LEAD_PRODUCT_EMOJI):
        score += 5.0  # "📦 Produto" (formato Mercado em conta e similares)
    elif lead and not lead[0].isalnum() and unicodedata.category(lead[0]) == "So":
        score += 0.5  # outro emoji no início (⚡ Produto, 🔋 Produto)
    # CAIXA ALTA (gancho tipo "ESSE ACHADO TÁ VALENDO MUITO")
    letters = [c for c in title if c.isalpha()]
    if len(letters) >= 6 and sum(map(str.isupper, letters)) / len(letters) >= 0.85:
        score -= 3.0
    hooks = sum(1 for w in words if w in _HOOK_WORDS)
    if "black friday" in norm:
        hooks += 1
    score -= min(hooks * 1.5, 4.5)
    if title.rstrip().endswith(("!", "?")) or "?" in title:
        score -= 2.0
    if norm in _STORE_LINES:
        score -= 4.0
    if _NOISE_WORDS.search(norm):
        score -= 3.0
    if letters and letters[0].islower() and len(letters) > 1 and letters[1].islower():
        score -= 1.5  # subtítulo em minúsculas ("nem que seja de você pra você")
    n = len(title)
    if n < 12:
        score -= 1.5
    elif 15 <= n <= 120:
        score += 1.0
    elif n > 150:
        score -= 1.5
    if len(words) <= 2:
        score -= 0.5
    pipes = raw_line.count("|")
    if pipes >= 2:
        score -= 2.0 + (1.5 if n > 100 else 0.0)  # descrição ("Feito com... | Ideal para...")
    if PRICE_RE.search(raw_line):
        score -= 1.0
    models = len(_MODEL_TOKEN.findall(norm)) + len(_UNIT_TOKEN.findall(norm))
    score += min(models * 1.5, 4.5)
    if any(w in _BRANDS for w in words) or any(f" {b} " in padded for b in (
            "black decker", "calvin klein", "tp link", "hot wheels", "chilli beans")):
        score += 2.0
    if any(w in _PRODUCT_NOUNS for w in words):
        score += 1.5
    return score


def _only_model_tokens(title: str) -> bool:
    """True se o título é só variação/modelo ("20.000mAh 45W", "128GB"), sem nome."""
    words = normalize(title).split()
    return bool(words) and all(any(c.isdigit() for c in w) for w in words)


def best_title(lines: list[str]) -> str | None:
    """Título mais provável entre as linhas (None se nenhuma linha serve)."""
    best: tuple[float, str] | None = None
    for i, line in enumerate(lines):
        title = title_from_line(line)
        if not title:
            continue
        score = _score_title(line, title, i)
        if best is None or score > best[0]:
            best = (score, title)
    return best[1] if best else None


# ------------------------------------------------------------------ segmentação
def _blocks(lines: list[str]) -> list[list[str]]:
    blocks: list[list[str]] = [[]]
    for line in lines:
        if line.strip():
            blocks[-1].append(line)
        elif blocks[-1]:
            blocks.append([])
    return [b for b in blocks if b]


def _offer_from_lines(lines: list[str], fallback_link: str | None,
                      bare: bool = False) -> ParsedOffer | None:
    prices = _lines_prices(lines, bare)
    if not prices:
        return None
    title = best_title(lines)
    if not title:
        return None
    link = first_link("\n".join(lines)) or fallback_link
    return ParsedOffer(title=title, price=min(prices), link=link)


def _multi_by_blocks(blocks: list[list[str]], fallback_link: str | None,
                     bare: bool = False) -> list[ParsedOffer]:
    """Uma oferta por bloco, se >=2 blocos têm preço E título próprio."""
    priced = [b for b in blocks if any(line_prices(l, bare) for l in b)]
    if len(priced) < 2:
        return []
    offers = [_offer_from_lines(b, fallback_link, bare) for b in priced]
    if any(o is None for o in offers):
        return []
    return [o for o in offers if o]


def _multi_by_lines(lines: list[str], fallback_link: str | None,
                    bare: bool = False) -> list[ParsedOffer]:
    """Lista do tipo '• Produto A - R$ 99' / '• Produto B - R$ 59' (uma por linha)."""
    idx = [i for i, l in enumerate(lines) if line_prices(l, bare) and title_from_line(l)]
    if len(idx) < 2:
        return []
    offers: list[ParsedOffer] = []
    header: str | None = None
    for n, i in enumerate(idx):
        end = idx[n + 1] if n + 1 < len(idx) else len(lines)
        # link na própria linha ou nas linhas seguintes até o próximo produto
        link = first_link("\n".join(lines[i:end])) or fallback_link
        title = title_from_line(lines[i]) or ""
        if _only_model_tokens(title):
            # "💵 20.000mAh 45W: R$ 206" -> nome do produto vem do cabeçalho
            if header is None:
                header = best_title(lines[: idx[0]]) or ""
            if header:
                title = f"{header} {title}"[:MAX_TITLE_LEN]
        offers.append(ParsedOffer(title, min(line_prices(lines[i], bare)), link))
    titles = {normalize(o.title) for o in offers}
    return offers if len(titles) == len(offers) else []


_DIGIT_RE = re.compile(r"\d")


def extract_offers(text: str) -> list[ParsedOffer]:
    """Extrai as ofertas de uma mensagem. Lista vazia se não houver preço/título."""
    if not text or not _DIGIT_RE.search(text):
        return []
    # Sem nenhum "R$" na mensagem, aceita preço sem "R$" em linhas com indicador de preço.
    bare = PRICE_RE.search(text) is None
    if bare and not _BARE_CUE_RE.search(text):
        return []
    lines = text.splitlines()
    # Em listas, só reaproveita o link geral se a mensagem tiver um único link.
    shared_link = first_link(text) if len(URL_RE.findall(text)) == 1 else None
    multi = _multi_by_blocks(_blocks(lines), shared_link, bare)
    if multi:
        return multi
    multi = _multi_by_lines(lines, shared_link, bare)
    if multi:
        return multi
    single = _offer_from_lines(lines, first_link(text), bare)
    return [single] if single else []


def product_block(text: str, max_chars: int = 600) -> str:
    """Trecho da mensagem que descreve o produto (para busca): as linhas antes da primeira
    linha de preço, sem links e sem descrições longas ("... | ... | ..."). Limitado a
    `max_chars`."""
    if not text:
        return ""
    bare = PRICE_RE.search(text) is None
    out: list[str] = []
    size = 0
    for line in text.splitlines():
        if _lines_prices([line], bare):
            break
        cleaned = _clean_line(line)
        if not cleaned or (line.count("|") >= 2 and len(cleaned) > 100) or len(cleaned) > 250:
            continue
        out.append(cleaned)
        size += len(cleaned) + 1
        if size >= max_chars:
            break
    return " ".join(out)[:max_chars]
