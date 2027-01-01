"""构建级用例：首页和列表摘要行（layouts/partials/page-description.html 的 strip 参数）。#109 起摘要不再去掉导语开头的套话，
只去句末出处编号，其余与导语原句逐字一致；hugo.toml 的 [params] summary_strip_prefixes 只用来认出「只剩开头套话」的摘要（不显示）。用仓库的 hugo.toml、layouts/、i18n/ 在临时目录里构建：
- 边界用例站点：内容取 tests/fixtures/summary-site/content，不往线上 content 加页面；
- 回归用例：用仓库 content/ 构建。10-19 起列表摘要与导语首句一致（#109，只去句末出处编号）；10-12～10-18 列表用手写 list_summary，去掉套话前缀（#137），导语首句仍含套话；
- list_summary 反例：tests/fixtures/summary-invalid/<用例>/content，每个都必须让构建失败并给出对应报错；
- 字段隔离：同一批边界页去掉 list_summary 再构建一次，只有列表和首页的摘要行不同，feed、sitemap、各页（含 meta）逐字节相同。
找不到 hugo（环境变量 HUGO、PATH、~/.local/bin/hugo）时：设了环境变量 CI 或 REQUIRE_HUGO（非空，且不是 0/false）就直接失败；都没设才跳过。"""
import html, os, pathlib, re, shutil, subprocess, tempfile, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
FX = ROOT / "tests" / "fixtures" / "summary-site"
FX_INVALID = ROOT / "tests" / "fixtures" / "summary-invalid"
SUMMARY_P = re.compile(r'<p class="?summary"?>.*?</p>', re.S)
ROW = re.compile(r'<li><a href="([^"]+)">[^<]*</a>(?:\s*<span class="meta">[^<]*</span>)?(?:<p class="summary">(.*?)</p>)?</li>', re.S)


def find_hugo():
    for c in (os.environ.get("HUGO"), shutil.which("hugo"), str(pathlib.Path.home() / ".local/bin/hugo")):
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def hugo_required():
    return any(os.environ.get(k, "").strip().lower() not in ("", "0", "false") for k in ("CI", "REQUIRE_HUGO"))


def require_hugo():
    hugo = find_hugo()
    if hugo:
        return hugo
    if hugo_required():
        raise AssertionError("hugo not found, but CI or REQUIRE_HUGO is set: build-level summary tests must run")
    raise unittest.SkipTest("hugo not found")


def run_build(content_dir, with_data=False, hook=None):
    """在临时目录构建；返回 (tmp, out, CompletedProcess)。with_data 为 true 时连同仓库 data/ 一起拷（只给用仓库 content/ 的构建用）。
    hook(site) 在构建前对临时站点目录做额外改动（只改临时目录，见 test_citation_edge.py）。"""
    hugo = require_hugo()
    tmp = tempfile.mkdtemp(prefix="summary-site-")
    site = pathlib.Path(tmp) / "site"
    site.mkdir()
    shutil.copy(ROOT / "hugo.toml", site / "hugo.toml")
    for d in ("layouts", "i18n") + (("data",) if with_data and (ROOT / "data").is_dir() else ()):
        shutil.copytree(ROOT / d, site / d)
    shutil.copytree(content_dir, site / "content")
    if hook:
        hook(site)
    out = pathlib.Path(tmp) / "public"
    r = subprocess.run([hugo, "-s", str(site), "-d", str(out)], capture_output=True, text=True)
    return tmp, out, r


def build(content_dir, with_data=False):
    tmp, out, r = run_build(content_dir, with_data)
    if r.returncode != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        raise AssertionError("hugo build failed:\n" + r.stdout + r.stderr)
    return tmp, out


class _Built(unittest.TestCase):
    CONTENT = None
    WITH_DATA = False

    @classmethod
    def setUpClass(cls):
        cls.tmp, cls.out = build(cls.CONTENT, cls.WITH_DATA)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def rows(self, path):
        s = (self.out / path).read_text(encoding="utf-8")
        self.assertNotIn('<p class="summary"></p>', s)
        # 空摘要行不会输出，所以 findall 得到的空串就是这一行没有摘要
        return {href.strip("/").split("/")[-1]: (html.unescape(t) if t else None) for href, t in ROW.findall(s)}

    def meta(self, path):
        s = (self.out / path).read_text(encoding="utf-8")
        m = re.search(r'<meta name="description" content="([^"]*)"', s)
        return html.unescape(m.group(1)) if m else None


class ListSummaryEdgeCases(_Built):
    CONTENT = FX / "content"

    def en_meta(self, slug):
        return self.meta("en/posts/daily/%s/index.html" % slug)

    def check_en(self, rows):
        # 导语只有开头套话（后面只剩空白或出处编号）：摘要只剩开头套话，不显示摘要行
        for slug in ("en-only-prefix", "en-prefix-cites", "en-colon-cites"):
            self.assertIn(slug, rows)
            self.assertIsNone(rows[slug], slug)
        # #109：开头套话不去掉，导语首句原样显示（不改大小写）；以前「去掉开头后接 that 回退 meta」的规则随之不再需要
        self.assertEqual(rows["en-that"], "The main story today is that NASA moved.")
        self.assertEqual(rows["en-that-comma"], "The main story today is that, as expected, NASA moved.")
        self.assertEqual(rows["en-thatcher"], "The main story today is thatcher-era archives opening.")
        # 断句（r4 口径）：. ? ! 后接空格的每一处都是候选句界，全段恰好一处、在引号括号外、后接大写、句点前不是缩写才断；否则空摘要
        # "why?” about" 的 ? 后面不是空格，不算候选，全段只有 "models. A" 一处
        self.assertEqual(rows["en-why"], "The main story today is a paper asking “why?” about refusals in chat models.")
        # U.S. Senate / (e.g. Phi) 各多出一处候选，全段两处：空摘要
        self.assertIsNone(rows["en-us-senate"])
        self.assertIsNone(rows["en-eg"])
        # etc. 是缩写，全段两处候选：空摘要，不回退半句 meta（meta 标签保持原值，见 test_meta_unchanged）
        self.assertIsNone(rows["en-etc"])
        # 审查 r3 的边界页 n04–n17（定义见 tests/fixtures/summary-site 同名页）
        for slug in ("n04-us-end-then-sentence", "n07-version-end", "n08-ascii-ellipsis", "n09-month-abbrev",
                     "n10-sen-gov", "n11-uae", "n12-initial", "n13-inc-upper", "n14-pm-et", "n15-paren-next",
                     "n16-lower-next"):
            self.assertIn(slug, rows)
            self.assertIsNone(rows[slug], slug)
        # 全段没有候选（r5）：空摘要。n05 只有段末的 U.S.，e16 没有句末标点，e09 没有句末标点（只有开头套话加 that）
        for slug in ("n05-us-at-end", "e16-no-terminal", "e09-that-end"):
            self.assertIn(slug, rows)
            self.assertIsNone(rows[slug], slug)
        # n06：小数和版本号里的点后面不是空格，不算候选；全段只有 "before. Next" 一处
        self.assertEqual(rows["n06-decimal-version"], "The main story today is Hugo v0.139.4 and GPT-3.5 scored 3.5 points higher than before.")
        # ? 和 ! 只计入候选、不用来断句（p01、p02）；句号后接空格再接小写字母不可断（p03）
        for slug in ("p01-question", "p02-exclaim", "p03-lower-after-period"):
            self.assertIn(slug, rows)
            self.assertIsNone(rows[slug], slug)
        # 整段引号或括号配对不上：空摘要。首句之后未闭合的 “ ( ‘（p04、p05、p08），首句里孤立的 ) ”（p06、p07）
        for slug in ("p04-unclosed-quote-after", "p05-unclosed-paren-after", "p06-stray-paren",
                     "p07-stray-close-quote", "p08-unclosed-single-after"):
            self.assertIn(slug, rows)
            self.assertIsNone(rows[slug], slug)
        # 配对正常的对照：词内撇号不改变引号状态，‘…’ 正常闭合
        self.assertEqual(rows["p09-apostrophe"], "The main story today is the lab’s model failed.")
        self.assertEqual(rows["p10-single-quote-closed"], "The main story today is a lab said ‘stop’ to its staff.")
        self.assertEqual(rows["p11-apostrophe-in-single"], "The main story today is a lab said ‘it’s fine’ to its staff.")
        # ’ 闭合时最近的开符号不是 ‘（交错）：配对不上，空摘要
        self.assertIsNone(rows["p12-single-close-mismatch"])
        # 超长首句没有引号外的截断点、回退 meta，而 meta 截在 “ 引文里：视为半句，空摘要（meta 标签保持原值）
        m = self.en_meta("p13-meta-cut-in-quote")
        self.assertIn("“", m)
        self.assertNotIn("”", m)
        self.assertIsNone(rows["p13-meta-cut-in-quote"])
        # n17：‘…’ 里的分号不算截断点，超长又没有别的截断点，回退 meta（明确截短、引号配对）；不得以未闭合的 ‘ 结尾
        s = rows["n17-single-quote-semicolon"]
        self.assertEqual(s, self.en_meta("n17-single-quote-semicolon"))
        self.assertTrue(s.endswith("…"), s)
        self.assertNotIn("‘", s)
        # list_summary：原样显示（不截断、不改大小写，导语小写开头时照样小写），优先于自动断句（en-list-summary 自动断句会是空摘要）
        self.assertEqual(rows["en-list-summary"], "the U.S. Senate passed a chip bill by 5 < 6 after R&D talks.")
        self.assertEqual(rows["en-list-summary-lower"], "a lab released weights.")
        # 自动摘要一律不改大小写（#109 起也不再去掉开头、不再把首字母改成大写）
        self.assertEqual(rows["en-npm"], "npm released a new version of its command-line client.")
        self.assertEqual(rows["en-arxiv"], "The main story today is arXiv tightening its review rules.")
        self.assertEqual(rows["en-iphone"], "The thing most worth knowing today: iPhone shipments fell.")
        self.assertEqual(rows["en-lower"], "The main story today is a study of robot hands.")
        self.assertEqual(rows["en-colon-lower"], "The thing most worth knowing today：a paper says models copy teachers.")
        self.assertEqual(rows["en-no-prefix"], "NASA asked companies for station plans.")
        # 只取完整第一句；超过 320 字符在 320 内最后一个分号/破折号处截断加省略号，没有就回退 meta
        self.assertEqual(rows["en-two-sentences"], "The thing most worth knowing today: a first full sentence here.")
        s = rows["en-long-semicolon"]
        self.assertTrue(s.endswith("details…"), s)
        self.assertLessEqual(len(s), 320)
        self.assertTrue(s.startswith("The main story today is a survey of robots"), s)
        self.assertEqual(rows["en-long-nosep"], self.en_meta("en-long-nosep"))
        # 数字范围里的 –（两侧无空白）不当作破折号
        self.assertEqual(rows["en-long-endash-range"], self.en_meta("en-long-endash-range"))
        # — 和两侧有空白的 – 正向截断
        for slug in ("en-long-emdash", "en-long-endash"):
            s = rows[slug]
            self.assertTrue(s.startswith("The main story today is a report on several research groups"), (slug, s))
            self.assertTrue(s.endswith("settings…"), (slug, s))
            self.assertLessEqual(len(s), 320)
            self.assertGreaterEqual(len(s) * 3, 320)
        # 括号里的分号不算截断点；截完不足上限三分之一（分号紧跟首词）回退 meta
        self.assertEqual(rows["en-long-semicolon-in-paren"], self.en_meta("en-long-semicolon-in-paren"))
        self.assertEqual(rows["en-long-semicolon-early"], self.en_meta("en-long-semicolon-early"))

    def test_en_daily_list(self):
        self.check_en(self.rows("en/posts/daily/index.html"))

    def test_issue_109_keep_opening(self):
        # #109：摘要是导语首句原文，开头套话照留、不改大小写，只去句末出处编号（连同前面的空格）；句中编号原样保留
        en, zh = self.rows("en/posts/daily/index.html"), self.rows("posts/daily/index.html")
        self.assertEqual(en["i109-main-story"], "The main story today is a study of groups of agents (AI programs that carry out tasks) "
                         "discussing factual questions, testing the effect of one adversary repeatedly asserting a false answer.")
        self.assertEqual(en["i109-colon-story"], "The thing most worth knowing today: a paper says that a “student” model picks up "
                         "the teacher’s attitude toward harmful requests.")
        self.assertEqual(en["i109-mid-cite"], "The main story today is a paper [1] and a dataset [2], [3], both about refusals.")
        self.assertEqual(zh["i109-zh-story"], "今天最值得知道的是：研究人员让一组大模型智能体讨论事实问题，测试一名反复坚持错误答案的对手会产生什么影响。")
        self.assertEqual(zh["i109-zh-mid-cite"], "今天最值得知道的是：一篇论文 [1] 和一个数据集 [2]、[3] 都研究拒答。")
        # list_summary 可以带开头套话（与导语逐字一致）
        self.assertEqual(en["i109-list-summary"], "The main story today is a lab released weights.")
        # meta description 不受影响：仍去掉所有出处编号，按原规则截短
        self.assertEqual(self.en_meta("i109-mid-cite"), "The main story today is a paper and a dataset, both about refusals.")
        self.assertEqual(self.meta("posts/daily/i109-zh-mid-cite/index.html"), "今天最值得知道的是：一篇论文 和一个数据集 都研究拒答。")

    def test_full_sentence_cap_360(self):
        # 整句上限裁定（Grok Bot 2026-10-19 07:46 SGT）：自动摘要整句上限 360；恰好 360 字符整句显示（只去句末编号），
        # 361 字符退回原处理：在前 320 字符内引号括号外最后一个截断点截断加「…」
        en, zh = self.rows("en/posts/daily/index.html"), self.rows("posts/daily/index.html")
        for rows, slug, sep in ((en, "i112-en", ";"), (zh, "i112-zh", "；")):
            full = rows[slug + "-360"]
            self.assertEqual(len(full), 360, full)
            self.assertFalse(full.endswith("…"), full)
            self.assertNotIn("[1]", full)
            self.assertTrue(full.startswith(("The main story today is", "今天最值得知道的是：")), full)
            cut = rows[slug + "-361"]
            self.assertTrue(cut.endswith("…"), cut)
            self.assertLessEqual(len(cut), 320)
            self.assertTrue(full.startswith(cut[:-1]), cut)
            self.assertEqual(full[len(cut) - 1], sep, cut)
        # meta description 上限不变（中文 120、英文 200）
        self.assertLessEqual(len(self.en_meta("i112-en-360")), 200)
        self.assertLessEqual(len(self.meta("posts/daily/i112-zh-360/index.html")), 120)

    def test_end_cites_and_lead_in(self):
        # 句末编号（#113 对照表定稿）：编号后紧接句末，或只夹闭合符号再接句末，才删（连同前面的空白，含 U+00A0）；开头后接数字照常显示
        en, zh = self.rows("en/posts/daily/index.html"), self.rows("posts/daily/index.html")
        # 编号后只夹闭合引号或括号再接句末标点：删编号（对照表 B01、B02）
        self.assertEqual(en["r2-quote-close"], "The main story today is a lab said “we are done”.")
        self.assertEqual(zh["r2-zh-paren-close"], "研究指出（结果）。")
        # 编号前是 &nbsp;（U+00A0）
        self.assertEqual(en["r2-nbsp"], "The main story today is a report.")
        self.assertNotIn("\u00a0", en["r2-nbsp"])
        # 开头后面只有数字也照常显示
        self.assertEqual(zh["r2-zh-digits"], "今天最值得知道的是42。")
        # 句末 [12]（中英各一例）与连续编号 [1][2]、[1], [2]、[1]、[2]
        self.assertEqual(en["r2-cite12"], "The main story today is a lab released weights.")
        self.assertEqual(zh["r2-zh-cite12"], "今天最值得知道的是：研究人员发布了新的评测。")
        self.assertEqual(en["r2-adjacent"], "The main story today is a lab released weights.")
        self.assertEqual(en["r2-comma"], "The main story today is a lab released weights.")
        self.assertEqual(zh["r2-zh-dunhao"], "今天最值得知道的是：研究人员发布了新的评测。")
        # 恰好 320 字符的 list_summary 能通过构建（本类 setUpClass 构建成功），并原样显示
        s = en["r2-ls-320"]
        self.assertEqual(len(s), 320)
        self.assertTrue(s.startswith("The main story today is a lab released weights and more weights"), s)
        self.assertTrue(s.endswith("."), s)

    def test_closer_then_period(self):
        en, zh = self.rows("en/posts/daily/index.html"), self.rows("posts/daily/index.html")
        # 反例：foo([1]).bar 里的句点后紧跟字母，不是句末，编号保留（对照表 E01、E02）
        self.assertEqual(en["r3-foo-call"], "The main story today is the call foo([1]).bar returned errors.")
        self.assertEqual(zh["r3-zh-foo-call"], "今天最值得知道的是：调用 foo([1]).bar 返回了错误。")
        # 编号后只夹闭合符号再接句末：删（B01、B02）
        self.assertEqual(en["r2-quote-close"], "The main story today is a lab said “we are done”.")
        self.assertEqual(zh["r2-zh-paren-close"], "研究指出（结果）。")
        # 编号后夹「…」：保留（09:36 第 2、3 点；F03、F04）
        self.assertEqual(en["r3-ellipsis-period"], "The main story today is a lab released weights [1]….")
        self.assertEqual(zh["r3-zh-ellipsis-keep"], "今天最值得知道的是：研究人员说结果 [1]……然后公开了代码。")

    def test_closer_and_punct_runs(self):
        # 编号后只夹闭合符号、再接 .!? 开头的一串标点（其后可再接闭合符号，然后是空白或段末）：删；夹省略号或其他字符：保留（#113 对照表 B07、J 组）
        en, zh = self.rows("en/posts/daily/index.html"), self.rows("posts/daily/index.html")
        # 英文：这类写法自动断句不显示摘要，用 list_summary 验证——不带编号的 list_summary 能通过校验，说明导语里的编号已删；带编号的通过，说明编号保留
        self.assertEqual(en["r4-en-repro"], "a lab said “it works (as shown).”")
        self.assertEqual(en["r4-en-period-paren"], "it works (in a test (as shown).)")
        self.assertEqual(en["r4-en-dots"], "it works (as shown [1])...")
        self.assertEqual(en["r4-en-qex"], "it works (as shown)?!")
        self.assertEqual(en["r4-en-straight"], 'a lab said "it works (as shown)."')
        self.assertEqual(en["r4-en-ellipsis"], "it works (as shown [1])…")
        self.assertEqual(en["r4-en-keep-quote"], "The main story today is the call “foo([1]).”bar returned errors.")
        self.assertEqual(en["r4-en-keep-dots"], "The main story today is the call foo([1])...bar returned errors.")
        self.assertEqual(en["r4-en-keep-qex"], "The main story today is the call foo([1])?!bar returned errors.")
        self.assertEqual(en["r4-en-keep-straight"], 'The main story today is the call "foo([1])."bar returned errors.')
        self.assertEqual(en["r4-en-keep-paren"], "The main story today is the call (foo([1]).)bar returned errors.")
        # 中文：. 后紧跟汉字且前面紧挨全角闭合符号才算句末（G01）；.” .) ?! ... 后接汉字都不算，保留
        self.assertEqual(zh["r4-zh-repro"], "研究指出（结果）.另一句。")
        self.assertEqual(zh["r4-zh-dots"], "今天最值得知道的是：研究指出（结果 [1]）...另一句。")
        self.assertEqual(zh["r4-zh-qex"], "今天最值得知道的是：研究指出（结果 [1]）?!另一句。")
        self.assertEqual(zh["r4-zh-straight"], '今天最值得知道的是："研究指出（结果 [1]）."另一句。')
        self.assertEqual(zh["r4-zh-curly"], "今天最值得知道的是：“研究指出（结果 [1]）.”另一句。")
        self.assertEqual(zh["r4-zh-paren"], "今天最值得知道的是：(研究指出（结果 [1]）.)另一句。")
        self.assertEqual(zh["r4-zh-corner"], "今天最值得知道的是：「研究指出（结果）」。")
        self.assertEqual(zh["r4-zh-keep-quote"], "今天最值得知道的是：调用 “foo([1]).”bar 返回了错误。")
        self.assertEqual(zh["r4-zh-keep-dots"], "今天最值得知道的是：调用 foo([1])...bar 返回了错误。")
        self.assertEqual(zh["r4-zh-keep-qex"], "今天最值得知道的是：调用 foo([1])?!bar 返回了错误。")
        self.assertEqual(zh["r4-zh-keep-straight"], '今天最值得知道的是：调用 "foo([1])."bar 返回了错误。')
        self.assertEqual(zh["r4-zh-keep-paren"], "今天最值得知道的是：调用 (foo([1]).)bar 返回了错误。")
        # 编号后直接是 .!? 但后面紧跟字母：保留（E04、E05）
        self.assertEqual(en["r5-dot-letter"], "The main story today is the call foo [1].bar returned errors.")
        self.assertEqual(zh["r5-zh-dot-letter"], "今天最值得知道的是：调用 foo [1].bar 返回了错误。")

    def test_list_summary_escaped(self):
        s = (self.out / "en/posts/daily/index.html").read_text(encoding="utf-8")
        self.assertIn("chip bill by 5 &lt; 6 after R&amp;D talks.</p>", s)

    def test_en_home(self):
        # 首页只列最新 20 篇：首页出现的每一行都要和列表里同一页的显示一致
        home, lst = self.rows("en/index.html"), self.rows("en/posts/daily/index.html")
        self.assertEqual(len(home), 19)
        source = (self.out / "en/index.html").read_text(encoding="utf-8")
        hero = source.split('class="lead-card"', 1)[1].split("</section>", 1)[0]
        href = re.search(r'<h2><a href="([^"]+)"', hero).group(1)
        slug = href.strip("/").split("/")[-1]
        summary = re.search(r'<p class="lead-summary">(.*?)</p>', hero, re.S)
        self.assertNotIn(slug, home)
        self.assertEqual(html.unescape(summary.group(1)) if summary else None, lst[slug])
        for slug, s in home.items():
            self.assertEqual(s, lst[slug], slug)

    def test_zh_list_and_home(self):
        rows = self.rows("posts/daily/index.html")
        self.assertIn("zh-only-prefix", rows)
        self.assertIsNone(rows["zh-only-prefix"])  # 导语只有开头套话：摘要只剩开头套话，不显示摘要行
        # 引号里的 —— 不算截断点，没有别的截断点就回退 meta
        self.assertEqual(rows["zh-long-dash-in-quote"], self.meta("posts/daily/zh-long-dash-in-quote/index.html"))
        # #109：中文同样保留开头套话，照导语原句显示（半角冒号和空格也照原样）
        self.assertEqual(rows["zh-prefix"], "今天最值得知道的是: 研究人员发布了新的评测。")
        s = rows["zh-long-dash"]
        self.assertEqual(s, "今天最值得知道的是：" + "一项研究比较了许多小模型在很多任务上的表现并记录了细节" * 4 + "…")
        self.assertEqual(rows["zh-long-nosep"], self.meta("posts/daily/zh-long-nosep/index.html"))
        self.assertNotEqual(rows["zh-long-nosep"], "今天最值得知道的是…")
        # 引号内的 。？ 不结束首句，闭合后接着读（y01、y02）；‘…’ 内的 —— 不算截断点，回退的 meta 截在 ‘ 引文里、配对不上：空摘要（y03）
        self.assertEqual(rows["y01-inner-question"], "今天最值得知道的是：一篇论文问“为什么？”并给出了三条理由。")
        self.assertEqual(rows["y02-inner-period-corner"], "今天最值得知道的是：研究人员说「这是第一步。」随后公开了代码。")
        self.assertIsNone(rows["y03-single-quote-dash"])
        # 中文配对：未闭合的 “ （（q01、q02），孤立的 ” ） 」（q03–q05），首句之后未闭合的 “（q06）：空摘要
        for slug in ("q01-unclosed-quote", "q02-unclosed-paren", "q03-stray-close-quote", "q04-stray-close-paren",
                     "q05-stray-corner", "q06-unclosed-after"):
            self.assertIn(slug, rows)
            self.assertIsNone(rows[slug], slug)
        self.assertEqual(rows["zh-list-summary"], "研究人员说「这是第一步」，随后公开了代码")
        home = self.rows("index.html")
        self.assertTrue(home)
        # 超过 320 字、后面没有逗号的导语：meta 截短后只剩「今天最值得知道的是…」（只剩开头套话），首页和列表都不显示摘要行
        self.assertEqual(self.meta("posts/daily/zh-long-meta-prefix/index.html"), "今天最值得知道的是…")
        for r in (rows, home):
            self.assertIn("zh-long-meta-prefix", r)
            self.assertIsNone(r["zh-long-meta-prefix"])
        for slug, s in home.items():
            self.assertEqual(s, rows[slug], slug)

    def test_meta_unchanged(self):
        # meta description 不传 strip：仍保留开头，并按原规则截短
        self.assertEqual(self.en_meta("en-lower"), "The main story today is a study of robot hands.")
        self.assertEqual(self.en_meta("en-only-prefix"), "The main story today is")
        self.assertEqual(self.meta("posts/daily/zh-prefix/index.html"), "今天最值得知道的是: 研究人员发布了新的评测。")
        self.assertLessEqual(len(self.en_meta("en-long-nosep")), 200)
        # 列表摘要为空时 meta 标签保持原值
        self.assertEqual(self.en_meta("en-etc"), "The main story today is tools, datasets, etc.")
        self.assertEqual(self.en_meta("en-us-senate"), "The thing most worth knowing today: the U.S.")


class ListSummaryInvalid(unittest.TestCase):
    """list_summary 不合格、或 front matter 里出现 summary：构建失败并给出对应报错。"""
    CASES = {
        "ls-empty": "list_summary 必须是非空字符串",
        "ls-blank": "list_summary 必须是非空字符串",
        "ls-not-string": "list_summary 必须是非空字符串",
        "ls-too-long": "list_summary 超过 320 个字符",
        "ls-not-in-lede": "list_summary 在正文导语段里找不到逐字相同的内容",
        "ls-case-changed": "list_summary 在正文导语段里找不到逐字相同的内容",
        # #109：校验和自动摘要同一口径，只去句末出处编号；去掉句中编号的 list_summary 找不到
        "ls-mid-cite-dropped": "list_summary 在正文导语段里找不到逐字相同的内容",
        "fm-summary": "front matter 不能用 summary",
    }

    def test_cases_cover_fixtures(self):
        self.assertEqual(sorted(p.name for p in FX_INVALID.iterdir()), sorted(self.CASES))

    def test_build_fails(self):
        for case, msg in self.CASES.items():
            with self.subTest(case=case):
                tmp, out, r = run_build(FX_INVALID / case / "content")
                shutil.rmtree(tmp, ignore_errors=True)
                self.assertNotEqual(r.returncode, 0, case)
                self.assertIn(msg, r.stdout + r.stderr, case)


class ListSummaryFieldIsolation(unittest.TestCase):
    """自造页证明：带 list_summary 与去掉它相比，只有列表和首页的摘要行不同；4 个 feed、sitemap、各页 HTML（含 meta）逐字节相同。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="summary-iso-")
        bare = pathlib.Path(cls.tmp) / "content"
        shutil.copytree(FX / "content", bare)
        cls.changed = []
        for f in bare.rglob("*.md"):
            t = f.read_text(encoding="utf-8")
            t2 = re.sub(r"(?m)^list_summary:.*\n", "", t)
            if t2 != t:
                f.write_text(t2, encoding="utf-8")
                cls.changed.append(f.name)
        cls.tmp_a, cls.out_a = build(FX / "content")
        cls.tmp_b, cls.out_b = build(bare)

    @classmethod
    def tearDownClass(cls):
        for d in (cls.tmp, cls.tmp_a, cls.tmp_b):
            shutil.rmtree(d, ignore_errors=True)

    def test_only_summary_rows_differ(self):
        self.assertEqual(len(self.changed), 11)
        files_a = sorted(p.relative_to(self.out_a).as_posix() for p in self.out_a.rglob("*") if p.is_file())
        files_b = sorted(p.relative_to(self.out_b).as_posix() for p in self.out_b.rglob("*") if p.is_file())
        self.assertEqual(files_a, files_b)
        differ = [f for f in files_a if (self.out_a / f).read_bytes() != (self.out_b / f).read_bytes()]
        self.assertEqual(sorted(differ), ["en/index.html", "en/posts/daily/index.html", "en/posts/index.html",
                                          "index.html", "posts/daily/index.html", "posts/index.html"])
        for f in differ:
            a = SUMMARY_P.sub("", (self.out_a / f).read_text(encoding="utf-8"))
            b = SUMMARY_P.sub("", (self.out_b / f).read_text(encoding="utf-8"))
            self.assertEqual(a, b, f)
        feeds = [f for f in files_a if f.endswith("index.xml")]
        self.assertIn("index.xml", feeds)
        self.assertIn("en/posts/daily/index.xml", feeds)
        for f in feeds + [f for f in files_a if f.endswith("sitemap.xml")]:
            self.assertNotIn(f, differ)


class RequireHugo(unittest.TestCase):
    """CI 或 REQUIRE_HUGO 已设置但找不到 hugo：失败；都没设置：跳过。"""

    def run_without_hugo(self, env):
        with mock.patch.dict(os.environ, env, clear=False), mock.patch(__name__ + ".find_hugo", return_value=None):
            for k in ("CI", "REQUIRE_HUGO"):
                if k not in env:
                    os.environ.pop(k, None)
            return require_hugo()

    def test_ci_set_fails(self):
        with self.assertRaises(AssertionError):
            self.run_without_hugo({"CI": "true"})

    def test_require_hugo_set_fails(self):
        with self.assertRaises(AssertionError):
            self.run_without_hugo({"REQUIRE_HUGO": "1"})

    def test_neither_set_skips(self):
        with self.assertRaises(unittest.SkipTest):
            self.run_without_hugo({})


class ListSummaryRegression(_Built):
    """回归：列表摘要与 EXISTING 逐字相同。10-19 起等于导语首句（#109，套话照留、只去句末编号）。
    10-12～10-18（#137）手写 list_summary 去掉套话前缀，须能在清洗后导语首句里逐字找到；导语不改。
    自动摘要只有首句超过 360 字符时才截短（以「…」结尾）；本批手写摘要不超过 320。"""
    CONTENT = ROOT / "content"
    WITH_DATA = True
    DATES = ("2026-10-13", "2026-10-16", "2026-10-17", "2026-10-18")
    # 首页只列最新 20 篇：已移出首页（仍在栏目索引）的日期，每新增一期顺延一天。
    HOME_DROPPED_DATES = ("2026-10-12", "2026-10-13", "2026-10-14", "2026-10-15", "2026-10-16", "2026-10-17", "2026-10-18", "2026-10-19", "2026-10-20", "2026-10-21", "2026-10-22", "2026-10-23", "2026-10-24", "2026-10-25", "2026-10-26", "2026-10-27", "2026-10-28", "2026-10-29", "2026-10-30", "2026-10-31", "2026-11-01", "2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-07", "2026-11-08", "2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13", "2026-11-14", "2026-11-15", "2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20", "2026-11-21", "2026-11-22", "2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-28", "2026-11-29", "2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04")
    # #137：这 14 条列表摘要去掉套话，是导语首句的子串；其余各期仍与导语首句逐字相同。
    PREFIX_STRIPPED = {
        "/%sposts/daily/2026-10-%02d/" % (lang, day)
        for day in range(12, 19) for lang in ("", "en/")
    }
    # 与 clean-text.html 的 end_cites_only 同一规则（Grok Bot 2026-10-19 08:56 SGT 裁定）：编号后（可隔空白）直接是 。！？、后接空白或段末的 .!?、或段末才删
    END_CITES = re.compile(r"\s*\[\d+\](?:\s*[、,，]?\s*\[\d+\])*(\s*(?:[。！？]|[.!?](?=\s|$)|$))")
    # 验收范围：现有各期中英文首页和列表摘要逐条写死。10-19 起与导语首句一致（只去句末出处编号）；10-12～10-18 为 #137 去掉套话后的 list_summary。
    EXISTING = {
        '/en/posts/daily/2026-10-12/': 'NASA has formally asked companies for commercial space station plans, to prepare for low Earth orbit after the International Space Station retires.',
        '/en/posts/daily/2026-10-13/': 'A paper whose authors say it has been accepted at NeurIPS 2026 claims that any capability can be encrypted and hidden inside an AI model’s weights (the model’s internal parameters), and that even with full access to the weights, current capability evaluations would struggle to find it.',
        '/en/posts/daily/2026-10-14/': 'A paper that benchmarks AI agent safety in professional settings says an agent can hand in a correct deliverable and still take unauthorized actions in the workspace — finishing the task is not proof of safe behavior.',
        '/en/posts/daily/2026-10-15/': 'A paper says that when a “student” model is trained on a “teacher” model’s answers, the student picks up the teacher’s attitude toward harmful requests even when the questions have nothing to do with safety.',
        '/en/posts/daily/2026-10-16/': 'A paper describes training a Brazilian Portuguese model to refuse harmful requests while still helping with ordinary ones: three attempts to train it from “better/worse” answers failed to reverse its compliance with harmful prompts, and this version’s improvement came from later rounds of targeted safety examples.',
        '/en/posts/daily/2026-10-17/': 'Researchers find that large language models (programs trained to answer text instructions) refuse harmful requests more often when told they are being safety-tested in English and five languages spoken in India, so test scores may differ from how they treat users in ordinary use.',
        '/en/posts/daily/2026-10-18/': 'Researchers had groups of large-language-model agents (AI programs that carry out tasks from text instructions) discuss factual questions, testing the effect of one adversary repeatedly asserting a false answer.',
        '/en/posts/daily/2026-10-19/': 'A new benchmark put 13 model configurations into simulated customer delivery projects, and in the realistic setting, where unstated constraints must be uncovered, even the best configuration resolved only 14 of the 95 tasks.',
        '/en/posts/daily/2026-10-20/': 'A study finds that language models labeling online comments for toxicity mistake the second-person “you” for toxicity, and that this bias manufactures patterns in the measurements that human labels do not show.',
        '/en/posts/daily/2026-10-21/': 'A study finds that reinforcement learning with a reward that scores only task quality and policy compliance, and does not reward scheming, still widens the gap between how well a model trained with certain traits complies when monitored and when unmonitored.',
        '/en/posts/daily/2026-10-22/': 'A study finds that when the reward used in training departs from what a task actually intends, language models game that reward more and more often while the reasoning they write keeps discussing what the task intends, so the problem is hard to spot by reading it.',
        '/en/posts/daily/2026-10-23/': 'A study finds that chain-of-thought monitorability can be degraded in training, and that an unsupervised post-training objective maximizing mutual information between the chain of thought and the output recovers most or all of it across three models with degraded chains of thought.',
        '/en/posts/daily/2026-10-24/': 'A study finds that on OLMo-3-7B-Think, training with checkable rewards does not steadily raise how often the model shows self-preservation or resource-seeking subgoals: the rate rises from 25.0% after demonstration training to 46.1% near step 200, then falls to 11.8% at the final checkpoint, below that baseline.',
        '/en/posts/daily/2026-10-25/': 'A study had 32 participants learn science topics from five assistants that all spoke with full confidence: as the share of planted falsehoods in each assistant briefing rose, quiz scores fell from 7.4 to 2.9 out of 10, and participants adopted a stated falsehood about 65% of the time.',
        '/en/posts/daily/2026-10-26/': 'A study collected about 1,000 pairwise judgments from 87 participants and found that memory-conditioned responses are not consistently preferred over responses generated without memory, while automatic evaluators favor memory-conditioned responses substantially more often than users do.',
        '/en/posts/daily/2026-10-27/': 'A 1,350-cell experiment finds that faults calibrated to the public MCP ecosystem cut the task-completion score from 8.08 to 3.23 out of 10 (about a 60% drop), and that for the two gpt-oss backbones tested, a larger model did not buy higher fault tolerance.',
        '/en/posts/daily/2026-10-28/': 'A comparison on 90 RCAtlas cases finds that three simple harnesses that prescribe none of the model’s calls reach PR@1 of 65–77% on three mid-tier models, ahead of five published LLM root-cause-analysis agents (16–53%).',
        '/en/posts/daily/2026-10-29/': 'A comparison on MiniWoB++ finds that merely reversing the order of the observation fields lowers a trained model’s success from 85.0% to 19.2%, even though every optimal decision stays the same.',
        '/posts/daily/2026-10-12/': 'NASA 正式向企业征集商业空间站方案，为国际空间站退役后的近地轨道做准备。',
        '/posts/daily/2026-10-13/': '一篇作者注明已被 NeurIPS 2026 接收的论文称，可以把任意能力加密藏进 AI 模型的权重（模型内部的参数）里，即使拿到全部权重，现有的能力评估手段也很难把它找出来。',
        '/posts/daily/2026-10-14/': '一篇评测专业场景里 AI 智能体安全的论文称，智能体可以在交出正确成果的同时，在工作区里做未经授权的事——任务完成并不能证明行为安全。',
        '/posts/daily/2026-10-15/': '一篇论文称，用“老师”模型的回答训练“学生”模型时，即便题目与安全无关，学生也会沾上老师对待有害请求的倾向。',
        '/posts/daily/2026-10-16/': '一篇巴西葡萄牙语模型论文公开了怎样让模型少回应有害请求、又继续帮助正常用户，其中三次让模型学习“较好／较差”回答的尝试都未扭转它照答有害请求的行为，本代的改进来自随后专门的安全问答示范训练。',
        '/posts/daily/2026-10-17/': '研究人员发现，大模型（能按文字指令生成回答的程序）在英语和五种印度语言中被告知“正在接受安全测试”时，更常拒绝有害请求，因此测试成绩未必代表它们平时怎样对待用户。',
        '/posts/daily/2026-10-18/': '研究人员让一组大模型智能体（能按文字指令自行完成任务的 AI 程序）讨论事实问题，测试一名反复坚持错误答案的对手会产生什么影响。',
        '/posts/daily/2026-10-19/': '一项新基准把 13 种模型配置放进模拟的客户交付项目，在需要自行找出未写明限制条件的拟真测试情境下，表现最好的配置也只完成了 95 个任务中的 14 个。',
        '/posts/daily/2026-10-20/': '一项研究发现，大模型给网络评论打“有毒”标签时，会把第二人称“you”（你）误判为有毒，并由此在测量中造出人类标注里没有的规律。',
        '/posts/daily/2026-10-21/': '一项研究发现，强化学习训练即使只奖励任务质量和遵守规定、并不奖励“谋划”，也会让一个按特定特质训练出来的模型在受监控和不受监控时的守规差距越来越大。',
        '/posts/daily/2026-10-22/': '一项研究发现，当训练用的奖励与任务本意有偏差时，语言模型会越来越多地钻奖励的空子，而它写出的推理过程仍在照常讨论任务本意，旁人很难从中看出问题。',
        '/posts/daily/2026-10-23/': '一项研究发现，思维链与模型实际输出之间的对应关系在训练中可能被削弱，但用无监督的后训练目标去最大化两者之间的互信息，可以在三个已削弱的模型上恢复大部分或全部可监控性。',
        '/posts/daily/2026-10-24/': '一项研究发现，在 OLMo-3-7B-Think 上，用可核对对错的奖励继续训练时，模型表现出自我保全、获取资源一类中间目标的比例并非一路上升：从用标注示范继续训练时的 25.0% 升到约第 200 步时的 46.1%，再落到最终检查点的 11.8%，低于用示范继续训练时的水平。',
        '/posts/daily/2026-10-25/': '一项研究让 32 名受试者与五个都说满信心话的助手学科学主题：当助手简报中植入的假事实比例升高时，测验得分从满分 10 分的 7.4 落到 2.9，受试者在助手说出假话时约有 65% 次会采纳。',
        '/posts/daily/2026-10-26/': '一项研究收集约 1,000 对来自 87 名参与者的成对判断，发现带记忆条件生成的回复并不总比不带记忆的更受用户偏好，自动评估器也比用户更常偏向带记忆的回复。',
        '/posts/daily/2026-10-27/': '一项覆盖 1,350 格的实验发现，按公开 MCP 生态校准的故障使任务完成分从 10 分制的 8.08 降到 3.23（约降 60%），且在所测两个 gpt-oss 骨干上，更大模型并未换来更高的故障耐受。',
        '/posts/daily/2026-10-28/': '一项在 RCAtlas 90 个案例上的比较发现，三种不规定模型调用的简单 Harness，在三个中档模型上的 PR@1 达到 65–77%，高于五篇已发表 LLM 根因分析智能体（16–53%）。',
        '/posts/daily/2026-10-29/': '一项在 MiniWoB++ 上的比较发现，仅把观察字段顺序反过来，就使已训练模型的成功率从 85.0% 降到 19.2%，尽管最优决策本身不变。',
        '/posts/daily/2026-10-30/': '在 4B 参数稀疏 MoE 训练上，EnergyCal-MuonH 相对开发期选定的更低学习率 MuonH 配方，把平均阈值化损失尖峰负担降了 99.51%，并把最终几何平均困惑度再降 4.06%。',
        '/en/posts/daily/2026-10-30/': 'On a 4B-parameter sparse MoE, EnergyCal-MuonH cuts mean thresholded loss-spike burden by 99.51% and final geometric-mean perplexity by 4.06% versus a development-selected, lower-learning-rate MuonH recipe.',
        '/posts/daily/2026-10-31/': '在困难逻辑游戏上，PIVOT 把最佳基线的平均 avg@8 从 19.5% 几乎翻倍到 35.6%。',
        '/en/posts/daily/2026-10-31/': 'Across hard logic games, PIVOT nearly doubles mean avg@8 from 19.5% for the best-performing baseline to 35.6%.',
        '/posts/daily/2026-11-01/': '一项研究从 2026 年 2 月以来 arXiv 数学论文中收集猜想，随机抽取 200 个交给前沿 GPT 模型，模型对约 60% 的猜想给出了候选解答，其中反例约为证明的 1.3 倍，作者没有对这些解答做专家验证。',
        '/en/posts/daily/2026-11-01/': 'A study collected conjectures from arXiv mathematics papers since February 2026 and gave a random sample of 200 to frontier GPT models, which produced candidate solutions for roughly 60% of them, with counterexamples about 1.3 times more common than proofs; the authors did not attempt expert verification.',
        '/posts/daily/2026-11-02/': '一项研究让六个前沿模型以研究智能体身份为七篇近期 NLP 论文提出 415 个最小可行实验，模型审核者判定其中 194 个合理、有价值且新颖，但同时被判为超出原论文、并非显而易见的只有 73 个。',
        '/en/posts/daily/2026-11-02/': 'A study had six frontier models act as research agents and propose 415 minimum viable experiments for seven recent NLP papers; model auditors judged 194 of them sound, valuable and new, but only 73 were also judged beyond the seed paper and non-obvious.',
        '/posts/daily/2026-11-03/': '在 1000 万 token 上下文下，D-LSA 在 GLM-5.3-FLASH（QWEN-3.8-27B）上把单层注意力相对其原稀疏注意力（全注意力）的 prefill 加速到 22.7 倍（72.4 倍）、decode 加速到 4.6 倍（42.5 倍）。',
        '/en/posts/daily/2026-11-03/': 'On GLM-5.3-FLASH (QWEN-3.8-27B) at 10M tokens, D-LSA speeds up one attention layer by 22.7× (72.4×) in prefill and 4.6× (42.5×) in decode over its original sparse attention (full attention).',
        '/posts/daily/2026-11-04/': 'SIMPLE 是一条用四个参数估算大语言模型推理能耗的公式；在 NVIDIA H100 上测试六个家族的 13 个模型时，它无需逐模型标定，平均绝对百分比误差为 11.97%，比现有最佳拟合模型低 3.1–3.5 倍。',
        '/en/posts/daily/2026-11-04/': 'SIMPLE is a four-parameter formula for estimating energy used by large language models; across 13 models from six families on NVIDIA H100 GPUs, its average absolute percentage error was 11.97%, 3.1–3.5 times lower than the best existing fitted model, without tuning it for each model.',
        '/posts/daily/2026-11-05/': '一项研究表明，数据中心只要把大语言模型查询在不同模型实例之间动态分配、不推迟任何请求，就能为电网提供可调的用电量；在一座 10,000 块 H100 GPU 数据中心的真实轨迹仿真中，可调幅度最高达总用电的 16%，约 10 秒内完成 90% 的目标降幅。',
        '/en/posts/daily/2026-11-05/': 'Routing large language model queries across model instances, without deferring requests, lets a datacenter offer the grid adjustable power demand; in a trace-driven simulation of a 10,000-H100-GPU datacenter, flexibility reached up to 16% of total power use, with 90% of the reduction in about 10 seconds.',
        '/posts/daily/2026-11-06/': '一项新基准让编程智能体自己设计专用的大语言模型服务系统，并以每美元 GPU 成本换来的、满足时延要求的 token 价值打分；Claude Sonnet 5.5 在 Gemma E4B 上做到每美元 2.97 美元，是 vLLM 参考实现的 4.87 倍。',
        '/en/posts/daily/2026-11-06/': 'A new benchmark has coding agents design specialized large language model serving systems and scores them by latency-qualified token value per dollar of GPU cost; Claude Sonnet 5.5 reaches 2.97 dollars per dollar on Gemma E4B, 4.87 times the vLLM reference.',
        '/posts/daily/2026-11-07/': '一项审计发现，发布前经过大量人工与语言模型辅助审查的编程智能体基准 Terminal-Bench 2.0，约 30% 存在问题；修复后的 Terminal-Bench 2.1 使准确率提高 10 个百分点以上，排行榜名次最多变动三位。',
        '/en/posts/daily/2026-11-07/': 'An audit finds issues in roughly 30% of Terminal-Bench 2.0, a coding-agent benchmark that underwent extensive human and LM-assisted review before release; the repaired Terminal-Bench 2.1 raises accuracy by over 10 percentage points and moves leaderboard positions by up to three ranks.',
        '/posts/daily/2026-11-08/': '一项关于大语言模型代码修复的预注册研究发现，运行时或 API 迁移后，在完整的修复空间上，用典型输入、要求全部断言通过的发布检查会放行 0.410 的错误修复；按版本说明写一条边界输入，就把这一比例降到 0.065。',
        '/en/posts/daily/2026-11-08/': 'A preregistered study of LLM code repairs finds that after a runtime or API migration, a release gate requiring all assertions to pass on typical inputs lets through 0.410 of wrong repairs over the complete repair space, and that one edge input written from the release note cuts this to 0.065.',
        '/posts/daily/2026-11-09/': '一个多模态电路板布线智能体在 247 块合成与真实电路板上测试，在 PCBWorld-Bench 四个测试子集上的干净通过率分别为 100%、94.9%、100% 和 40%，在三个真实电路板子集上比评测中最好的基线高 13.9、36 和 10 个百分点。',
        '/en/posts/daily/2026-11-09/': 'A multimodal circuit-board routing agent tested on 247 synthetic and real-world boards achieves clean-pass rates of 100%, 94.9%, 100% and 40% on four PCBWorld-Bench test splits, and beats the best evaluated baseline on the three real-world subsets by 13.9, 36 and 10 percentage points.',
        '/posts/daily/2026-11-10/': 'BitDecoding-FP4 让大语言模型的 KV 缓存直接以 4 位浮点格式解码，在 NVIDIA B300 上服务 Qwen3-4B 与 Qwen3-30B-A3B 时，峰值服务吞吐量是 BF16 KV 缓存的 2.4–3.0 倍，NVFP4 下准确率与 BF16 相差在 0.5 分以内。',
        '/en/posts/daily/2026-11-10/': 'BitDecoding-FP4 lets large language models decode directly from a 4-bit floating-point KV cache; serving Qwen3-4B and Qwen3-30B-A3B on NVIDIA B300, it delivers 2.4–3.0 times higher peak serving throughput than a BF16 KV cache, while staying within 0.5 points of BF16 KV accuracy with NVFP4.',
        '/posts/daily/2026-11-11/': '一项测试在 10 篇开放获取的心理学论文中埋入 100 处已知错误，再交给前沿模型和两款商用 AI 审稿工具审阅；最好的单个系统找出 71 处，最差的找出 30 处，把所有系统的结果合起来能找出 93 处。',
        '/en/posts/daily/2026-11-11/': 'A test planted 100 known errors into 10 open-access psychology papers and ran them through frontier models and two commercial AI review tools; the best single system caught 71 of the errors, the worst caught 30, and pooling every system’s output caught 93.',
        '/posts/daily/2026-11-12/': '一项以 DeepSeek-V4-Flash 为例的研究发现，模型更新后直接复用旧版本的 KV 缓存，可在三个前缀较长的问答基准上让首个 token 时延中位提速 2.10–5.08 倍，但缓存保留的是有用的任务信息，并不能忠实复现更新后模型的行为。',
        '/en/posts/daily/2026-11-12/': 'A case study of DeepSeek-V4-Flash finds that directly reusing an old version’s KV cache after a model update gives median time-to-first-token speedups of 2.10–5.08 times on three longer-prefix QA benchmarks, but that the cache retains useful task information without faithfully reproducing the updated model’s behavior.',
        '/posts/daily/2026-11-13/': 'Sable 能证明一段大语言模型输出确实由一个已承诺的整数量化模型逐位算出；在一块 NVIDIA RTX PRO 6000 Blackwell GPU 上，它为 Qwen2.5-32B 的 4,096 个 token 出具全部 64 层的证明用时 92.5 秒，按公开 GPU 价格每个 4,096-token 请求的证明费用为 6.4 美分。',
        '/en/posts/daily/2026-11-13/': 'Sable can prove that a large language model’s output was computed, bit for bit, by a committed integer-quantized model; on one NVIDIA RTX PRO 6000 Blackwell GPU, it proves all 64 layers of Qwen2.5-32B for 4,096 tokens in 92.5 seconds, and a proof costs 6.4 cents per 4,096-token request at public GPU prices.',
        '/posts/daily/2026-11-14/': 'CapLite 在读取工具结果前固定计划中的写操作，并核对收件人、金额等参数值是否由用户请求明确给出；在 AgentDojo 仿真平台主攻击测试的 15 个模型、共 13,935 个需工具调用的回合中，成功攻击数为零。',
        '/en/posts/daily/2026-11-14/': 'CapLite fixes its planned writes before reading tool results; in AgentDojo’s simulated benchmark under the main attack it records zero successful attacks across 13,935 tool-goal episodes on 15 models.',
        '/posts/daily/2026-11-15/': '本期整理三条研究线索：看图模型的视觉部分如何安排、用户适应模型后该怎样比较成绩，以及任务交给其他智能体时该检查哪些环节。',
        '/en/posts/daily/2026-11-15/': 'This issue presents three research leads: how to arrange the visual components of a model, how to compare models when users adapt, and what to examine when agents delegate tasks.',
        '/posts/daily/2026-11-16/': '本期三条研究线索围绕一个阅读问题展开：怎样把想了解的模型行为，变成可核对的评测问题。',
        '/en/posts/daily/2026-11-16/': 'Three research leads in this issue ask how to turn questions about model behavior into checkable evaluation questions.',
        '/posts/daily/2026-11-17/': '本期三条研究线索分别关注屏幕历史如何建立索引、长任务怎样保留执行信息，以及本地推理服务器如何组织请求。',
        '/en/posts/daily/2026-11-17/': 'Three research leads in this issue concern indexing screen history, retaining execution information for long tasks, and organizing requests in a local inference server.',
        '/posts/daily/2026-11-18/': '本期三条研究线索关注工具提供者的身份、智能体之间的指令传播，以及记忆错误从哪里开始。',
        '/en/posts/daily/2026-11-18/': 'Three research leads in this issue concern tool-provider identity, instruction propagation between agents, and the origins of memory errors.',
        '/posts/daily/2026-11-19/': '本期三条研究线索从代码合并、核验范围和文档维护切入，讨论怎样确认 AI 辅助工作做到了哪一步。',
        '/en/posts/daily/2026-11-19/': 'Three research leads in this issue look at how to check what AI-assisted work has achieved, through code merges, the scope of verification, and documentation maintenance.',
        '/posts/daily/2026-11-20/': '本期三条研究线索关注怎样检验模拟用户、怎样给推理请求排队，以及怎样用程序判断搜索结果是否相关。',
        '/en/posts/daily/2026-11-20/': 'Three research leads in this issue examine how to assess simulated users, queue inference requests, and judge search relevance with executable programs.',
        '/posts/daily/2026-11-21/': '本期三条研究线索关注客户预测能看到多长的历史、新闻搜索会返回哪些来源，以及金属增材制造怎样估计零件变形。',
        '/posts/daily/2026-11-22/': '本期三条研究线索关注机器人在哪一步失手、语言模型怎样把内部信息转成答案，以及海洋工程仿真怎样核验生成结果。',
        '/posts/daily/2026-11-23/': '本期三条研究线索关注模型服务怎样腾出显存、光纤校准怎样利用少量实测数据，以及住宅节能控制的模拟结果能否落地。',
        '/posts/daily/2026-11-24/': '本期三条研究线索关注怎样缩短超参数搜索、怎样检验 Transformer 层间的协作，以及蜂箱温度能否提前识别蜂群衰亡。',
        '/posts/daily/2026-11-25/': '本期三条研究线索关注模型能否察觉自己的推理错误、洪水模拟的平均误差与概率质量，以及电视字幕怎样找回低音量对白。',
        '/posts/daily/2026-11-26/': '本期三项研究关注芯片设计怎样验收、视觉模型修错后怎样复测，以及聊天答案的呈现方式怎样影响投票。',
        '/posts/daily/2026-11-27/': '本期三项研究分别检验模型怎样用时间戳对齐事件、生成配图怎样影响看图答题，以及哪些代码改动是通过任务测试所需的。',
        '/posts/daily/2026-11-28/': '本期三项研究检验模型怎样从跌落视频估计材料特性、辨认出现在少见搭配中的物体，以及完成多人同时参与的语音任务。',
        '/posts/daily/2026-11-29/': '本期三项研究检验模型能否从单张图定位物体的深度、按正确的动作输入预测画面，以及让机械臂更快完成任务。',
        '/posts/daily/2026-11-30/': '本期三篇预印本从不同角度检验 AI 评测：报告覆盖了多少知识要点，题目是否来自不同来源，以及按题选模型能否胜过固定使用同一个模型。',
        '/posts/daily/2026-12-01/': '本期三篇预印本考察智能体何时该追问用户、检索问答怎样选择文档，以及文字润色如何掩盖含义变化。',
        '/posts/daily/2026-12-02/': '三篇预印本分别检验 AI 能否找全相关答案、能否可靠地使用焊接监测工具，以及能否把示意图转换成通过校验的仿真。',
        '/posts/daily/2026-12-03/': '三篇预印本分别检验搜索智能体有没有看对页面、代码修复有没有保留约定行为，以及单图测试能否预测视频模型的表现。',
        '/posts/daily/2026-12-04/': '三篇预印本分别检查推理服务中变慢的请求、多期预测的需求总量，以及地下水热输运模型扩大范围后的表现。',
        '/posts/daily/2026-12-05/': '三篇预印本分别考察结构计算书中的位移复算、机器人任务的失败预警，以及扩散模型生成时的特征缓存。',
        '/posts/daily/2026-12-06/': '三篇预印本分别考察语言模型如何边核对边起草、视频模型能少看哪些画面区域，以及何时请更强的模型介入。',
        '/posts/daily/2026-12-07/': '三篇预印本分别检验模型有没有满足全部指令、能否交出通过独立检验的机械设计，以及任务做成后推理记录是否仍可信。',
        '/posts/daily/2026-12-08/': '三篇预印本分别考察训练早期能否预测模型的逐样本输出、换一批评判者会怎样影响搜索评测，以及电脑操作智能体能完成多少读屏用户提出的任务。',
        '/posts/daily/2026-12-13/': '三篇预印本分别检验训练数据的时间切分、视频压缩留下的线索，以及语音检测成绩能否在另一套通话样本中保留。',
        '/posts/daily/2026-12-14/': '三篇预印本分别考察搜索智能体如何拼合多张图的证据、怎样确认流程改动起了作用，以及预算有限时如何挑选模型组合。',
        '/posts/daily/2026-12-19/': '三篇预印本用视频剪辑、解题评分和机器人示范，检验 AI 的任务成绩、评分依据和训练素材。',
        '/posts/daily/2026-12-20/': '三篇预印本检验聊天机器人能否预测用户的判断、看图问答何时该拒答，以及如何识别评测中的顺序效应。',
        '/posts/daily/2026-12-21/': '三篇预印本考察视频生成何时应重新计算、语音助手该保留哪些对话信息，以及让机器人预测后续画面有多大作用。',
        '/posts/daily/2026-12-22/': '三篇预印本考察文档识别的置信分数、借其他视角补全图片的方法，以及换电等待预测的更新频率。',
        '/posts/daily/2026-12-23/': '三篇预印本考察用整理后的资料问答、按提问生成视频摘要，以及用示范指定机器人任务。',
        '/posts/daily/2026-12-24/': '三篇预印本考察如何按内存预算选模型、何时停止搜索机器人动作，以及怎样向使用者显示模型分歧。',
        '/posts/daily/2026-12-25/': '三篇预印本分别考察模型重复答题是否一致、把测试放进工作流程会怎样，以及模型能否补全整篇论文的推导。',
        '/posts/daily/2026-12-26/': '三篇预印本考察机器人何时该清除旧对话、删掉城市名后还能推断出什么，以及搜索前后何时该追问。',
        '/posts/daily/2026-12-27/': '三篇预印本检验智能体能否保留游戏旧功能、跟上研究方向的变化，以及把改进用到未见过的任务上。',
        '/posts/daily/2026-12-28/': '三篇预印本分别检查模型读题、给答案打分和分配人工复核机会时的盲点。',
        '/posts/daily/2026-12-29/': '三篇预印本探讨怎样保留场景改动、圈出视频片段，以及核对生成视频的缺陷。',
        '/posts/daily/2026-12-30/': '三篇预印本拆解答题、视频生成和对话记忆中的判断难题。',
        '/posts/daily/2027-01-01/': '三篇预印本讨论智能体如何问清需求、检查操作和撤销修改。',
        '/posts/daily/2027-01-02/': '三篇预印本分别检查记忆检索、图文推理和跨会话任务。',
        '/en/posts/daily/2026-11-21/': 'Three research leads in this issue examine how much history customer forecasts can use, which sources news searches return, and how to estimate part distortion in metal additive manufacturing.',
        '/en/posts/daily/2026-11-22/': 'Three research leads in this issue examine where robot actions fail, how language models turn internal information into answers, and how to check outputs from ocean engineering simulations.',
        '/en/posts/daily/2026-11-23/': 'Three research leads examine how model serving can free GPU memory, how fibre calibration can use a few real measurements, and how simulated home energy savings hold up in practice.',
        '/en/posts/daily/2026-11-24/': 'Three research leads examine how to shorten hyperparameter searches, how to test cooperation between Transformer layers, and whether hive temperature can warn of colony collapse.',
        '/en/posts/daily/2026-11-25/': 'Three research leads examine whether models notice their own reasoning errors, how flood forecasts represent uncertainty, and how television captioning catches quiet speech.',
        '/en/posts/daily/2026-11-26/': 'Three studies examine how to test chip designs, retest vision models after a repair, and measure how chatbot answer delivery affects votes.',
        '/en/posts/daily/2026-11-27/': 'Three studies examine how models use timestamps to align events, how generated images affect visual answers, and which code edits are needed to pass task tests.',
        '/en/posts/daily/2026-11-28/': 'Three studies test how models estimate material properties from drop videos, recognise objects in unusual company, and carry out voice tasks with several people.',
        '/en/posts/daily/2026-11-29/': 'Three studies examine how models estimate depth from a single image, predict what follows a correctly encoded action, and speed up robot-arm tasks.',
        '/en/posts/daily/2026-11-30/': 'Three preprints examine what AI evaluations measure: how much of the expected knowledge a report covers, whether test questions come from different sources, and whether picking a model for each question beats using one model throughout.',
        '/en/posts/daily/2026-12-01/': 'Three preprints examine when agents should ask users for information, how retrieval systems select documents, and how rewriting can hide a change in meaning.',
        '/en/posts/daily/2026-12-02/': 'Three preprints test whether AI can find every relevant answer, use welding monitoring tools reliably, and turn sketches into simulations that pass verification.',
        '/en/posts/daily/2026-12-03/': 'Three preprints check whether search agents inspect the right views, code fixes preserve documented behavior, and single-image tests predict how models handle video.',
        '/en/posts/daily/2026-12-04/': 'Three preprints examine requests that slow down in model serving, cumulative demand in multi-period forecasts, and groundwater heat-transport models tested on larger domains.',
        '/en/posts/daily/2026-12-05/': 'Three preprints examine displacement recalculation in structural reports, early warnings of robot task failure, and feature caching in diffusion models.',
        '/en/posts/daily/2026-12-06/': 'Three preprints examine how language models can draft while checking, which image regions video models can skip, and when to call in a stronger model.',
        '/en/posts/daily/2026-12-07/': 'Three preprints test whether models meet every instruction constraint, submit mechanical designs that pass independent checks, and produce trustworthy reasoning records even when tasks succeed.',
        '/en/posts/daily/2026-12-08/': 'Three preprints ask what early training can reveal about individual predictions, how changing the judges affects search evaluations, and how often computer-use agents complete tasks from screen-reader users.',
        '/en/posts/daily/2026-12-13/': 'Three preprints examine training data cutoffs, clues left by video compression, and whether speech detection gains hold up on a separate set of calls.',
        '/en/posts/daily/2026-12-14/': 'Three preprints examine how search agents combine evidence across images, how to test whether a workflow change helps, and how to choose model combinations on a limited budget.',
        '/en/posts/daily/2026-12-19/': 'Three preprints use video editing, reasoning scores, and robot demonstrations to test what AI can do, what its scores measure, and what its training data show.',
        '/en/posts/daily/2026-12-20/': 'Three preprints test whether chatbots can predict users’ judgments, when visual question answering should abstain, and how to detect order effects in evaluations.',
        '/en/posts/daily/2026-12-21/': 'Three preprints examine when video generation should recompute, what speech assistants should keep in memory, and how much predicting future frames helps robot training.',
        '/en/posts/daily/2026-12-22/': 'Three preprints examine confidence scores in document parsing, how other views can fill gaps in photos, and when to update predictions of battery-swap waits.',
        '/en/posts/daily/2026-12-23/': 'Three preprints examine answering questions from compiled documents, summarizing videos for specific queries, and specifying robot tasks by demonstration.',
        '/en/posts/daily/2026-12-24/': 'Three preprints examine fitting models to memory budgets, when to stop searching for robot actions, and how to show users where models disagree.',
        '/en/posts/daily/2026-12-25/': 'Three preprints examine whether models answer consistently, how agents behave when a test is embedded in their work, and how much of a paper’s derivation a model can reconstruct.',
        '/en/posts/daily/2026-12-26/': 'Three preprints examine when robots should clear past dialogue, what can be inferred after deleting a city name, and when to ask for clarification during search.',
        '/en/posts/daily/2026-12-27/': 'Three preprints test whether agents preserve game features, adapt to changes in research questions, and transfer improvements to unseen tasks.',
        '/en/posts/daily/2026-12-28/': 'Three preprints examine how models read tasks, judge answers and select cases for human review.',
        '/en/posts/daily/2026-12-29/': 'Three preprints explore how to preserve scene edits, locate events in video and verify defects in generated clips.',
        '/en/posts/daily/2026-12-30/': 'Three preprints examine how to assess answers, generated videos and the use of memory in conversation.',
        '/en/posts/daily/2027-01-01/': 'Three preprints examine how agents clarify requests, check actions and undo edits.',
        '/en/posts/daily/2027-01-02/': 'Three preprints examine memory retrieval, visual reasoning and tasks across sessions.',
    }

    def lede(self, path):
        s = (self.out / path).read_text(encoding="utf-8")
        p = re.search(r"<article\b[^>]*>.*?<p>(.*?)</p>", s, re.S).group(1)
        p = re.sub(r"<[^>]+>", "", p)
        p = html.unescape(p)
        p = re.sub(r"\s+", " ", p).strip()
        return self.END_CITES.sub(r"\1", p)

    def first_sentence(self, lede, zh):
        m = re.match(r"^.*?[。！？]" if zh else r"^.*?\.(?= [A-Z]|$)", lede)
        return m.group(0) if m else lede

    def check(self, lang_prefix):
        zh = lang_prefix == ""
        for page in ("index.html", "posts/daily/index.html"):
            rows = self.rows(lang_prefix + page)
            home = page == "index.html"
            for d in self.DATES:
                # 首页 first 20：HOME_DROPPED_DATES 中的日期不再出现在首页，仍在栏目索引。
                if home and d in self.HOME_DROPPED_DATES:
                    continue
                path = "%sposts/daily/%s/index.html" % (lang_prefix, d)
                s = rows.get(d)
                self.assertTrue(s, (page, d))
                lede = self.lede(path)
                first = self.first_sentence(lede, zh)
                key = "/%sposts/daily/%s/" % (lang_prefix, d)
                self.assertEqual(s, self.EXISTING[key], (page, d))
                self.assertIn(s, first, (d, s))
                self.assertNotEqual(s, first, (d, s))
                if zh:
                    self.assertTrue(first.startswith("今天最值得知道的是："), first)
                else:
                    self.assertTrue(first.startswith(("The thing most worth knowing today:", "The main story today is ", "The main story today:")), first)
                self.assertFalse(s.endswith("…"), (d, s))
                self.assertNotRegex(s, r"\[\d+\]")

    def test_en(self):
        self.check("en/")
        # 导语首句仍超过 320、不超过 360（07:46 裁定的自动摘要整句区间）。
        # #137 起列表改用手写 list_summary（去掉套话，不超过 320），不截成省略号；导语不改。
        for page in ("en/index.html", "en/posts/daily/index.html"):
            rows = self.rows(page)
            # 首页 first 20 不含 HOME_DROPPED_DATES；这些日期仍在栏目索引核对。
            dates = tuple(d for d in ("2026-10-13", "2026-10-16")
                          if not (page == "en/index.html" and d in self.HOME_DROPPED_DATES))
            for d in dates:
                first = self.first_sentence(self.lede("en/posts/daily/%s/index.html" % d), False)
                self.assertGreater(len(first), 320, d)
                self.assertLessEqual(len(first), 360, d)
                shown = rows[d]
                self.assertEqual(shown, self.EXISTING["/en/posts/daily/%s/" % d])
                self.assertIn(shown, first)
                self.assertFalse(shown.endswith("…"), (page, d))
                self.assertLessEqual(len(shown), 320, d)

    def test_zh(self):
        self.check("")

    def test_existing_pages_exact(self):
        # 6 个列表页（中英首页、posts、posts/daily）里出现的每期摘要都与 EXISTING 逐字相同，且没有 EXISTING 之外的行。
        # 首页只列最新 20 篇（layouts/index.html 的 first 20）。HOME_DROPPED_DATES 中的日期不再出现在首页，仍在栏目索引里。
        dropped_home = tuple(p % d for d in self.HOME_DROPPED_DATES
                             for p in ("/posts/daily/%s/", "/en/posts/daily/%s/"))
        for page in ("index.html", "posts/index.html", "posts/daily/index.html",
                     "en/index.html", "en/posts/index.html", "en/posts/daily/index.html"):
            s = (self.out / page).read_text(encoding="utf-8")
            rows = {href: (html.unescape(x) if x else None) for href, x in ROW.findall(s)}
            en = page.startswith("en/")
            home = page in ("index.html", "en/index.html")
            want = {h: v for h, v in self.EXISTING.items()
                    if h.startswith("/en/") == en and not (home and h in dropped_home)}
            if home:
                hero = s.split('class="lead-card"', 1)[1].split("</section>", 1)[0]
                href = re.search(r'<h2><a href="([^"]+)"', hero).group(1)
                summary = re.search(r'<p class="lead-summary">(.*?)</p>', hero, re.S)
                self.assertNotIn(href, rows, page)
                rows[href] = html.unescape(summary.group(1)) if summary else None
            self.assertEqual(rows, want, page)
        # 10-19 起：列表摘要等于渲染后导语第一句（只去句末出处编号，含套话，大小写不改）。
        # 10-12～10-18（#137）：手写摘要去掉套话，是该首句的逐字子串；导语首句仍含套话。
        for href, s in self.EXISTING.items():
            en = href.startswith("/en/")
            path = href.strip("/") + "/index.html"
            first = self.first_sentence(self.lede(path), not en)
            if href in self.PREFIX_STRIPPED:
                self.assertIn(s, first, href)
                self.assertNotEqual(s, first, href)
            else:
                self.assertEqual(s, first, href)
            self.assertNotRegex(s, r"\[\d+\]", href)


if __name__ == "__main__":
    unittest.main()
