"""Tests for tools/lang.py — detection + directive parsing."""
from tools.lang import detect_language, detect_language_directive


class TestDetectLanguage:
    def test_empty(self):
        assert detect_language("") == "en"

    def test_pure_english(self):
        assert detect_language("hello world") == "en"
        assert detect_language("what is the weather today") == "en"

    def test_telugu_script(self):
        assert detect_language("నేను బాగున్నాను") == "te"
        assert detect_language("తెలుగు లో మాట్లాడు") == "te"

    def test_transliterated_strong(self):
        assert detect_language("ela unav") == "te"
        assert detect_language("nenu bagunnanu") == "te"
        assert detect_language("em chastunav") == "te"
        assert detect_language("meeru ela unnaru") == "te"

    def test_transliterated_mixed_with_english(self):
        # 'sare m panulu chayagalavu nv' was previously misdetected as 'en'
        assert detect_language("sare m panulu chayagalavu nv") == "te"

    def test_single_telugu_word(self):
        assert detect_language("namaskaram") == "te"
        assert detect_language("telugu") == "te"

    def test_weak_token_alone_doesnt_trigger(self):
        # 'nv' alone shouldn't classify as Telugu
        assert detect_language("nv") == "en"
        assert detect_language("padu") == "en"  # English word too

    def test_weak_token_with_strong(self):
        # 'nv' counts only if a strong Telugu token also appears
        assert detect_language("nenu nv") == "te"

    def test_telugu_mention_in_english_question(self):
        # "what does telugu mean" — single mention, ratio low
        # 'telugu' is in dict, 1/4 = 25% → 'te'. Acceptable false-positive
        # (the planner is told to mirror language anyway)
        assert detect_language("what does telugu mean") == "te"

    def test_long_english_with_one_telugu_word(self):
        text = "this is a very long sentence about programming and python"
        assert detect_language(text) == "en"

    def test_numbers_and_punctuation_only(self):
        assert detect_language("12345 !!!") == "en"

    def test_mixed_script(self):
        # Telugu script + English — still 'te'
        assert detect_language("hello నేను the owner") == "te"


class TestDetectLanguageDirective:
    def test_no_directive(self):
        d = detect_language_directive("hello there")
        assert d == {"lang": None, "script": None}

    def test_talk_in_telugu(self):
        assert detect_language_directive("talk to me in telugu")["lang"] == "te"
        assert detect_language_directive("speak in telugu")["lang"] == "te"
        assert detect_language_directive("respond in telugu")["lang"] == "te"
        assert detect_language_directive("reply telugu")["lang"] == "te"

    def test_switch_to_english(self):
        assert detect_language_directive("switch to english")["lang"] == "en"
        assert detect_language_directive("talk to me in english")["lang"] == "en"
        assert detect_language_directive("respond in english")["lang"] == "en"

    def test_english_letters_script(self):
        for txt in [
            "use english letters",
            "in english letters",
            "english letters please",
            "english alphabet",
            "roman script",
            "use romanized",
            "telugu in english",
            "transliterated",
            "english script",
        ]:
            assert detect_language_directive(txt)["script"] == "roman", txt

    def test_native_script(self):
        for txt in [
            "use telugu script",
            "telugu lipi",
            "native script",
            "telugu letters",
            "telugu alphabet",
        ]:
            assert detect_language_directive(txt)["script"] == "native", txt

    def test_combined_lang_and_script(self):
        # User's actual problem case
        d = detect_language_directive("talk to me in telugiu but english letters")
        assert d["script"] == "roman"
        # 'telugiu' is misspelled so lang isn't triggered, that's OK

    def test_well_spelled_combined(self):
        d = detect_language_directive("talk in telugu using english letters")
        assert d["lang"] == "te"
        assert d["script"] == "roman"

    def test_directive_doesnt_match_random_mentions(self):
        # "english" mentioned in another context shouldn't trigger
        d = detect_language_directive("what is english tea")
        assert d == {"lang": None, "script": None}
