"""Build a miniature Whisper model with random weights.

Its text is gibberish, but it loads and runs through the real faster-whisper
and CTranslate2 code, so version clashes show up without a big download.
"""

import json

import numpy as np
from ctranslate2.specs import whisper_spec
from faster_whisper.tokenizer import _LANGUAGE_CODES
from tokenizers import Tokenizer, decoders, models, pre_tokenizers

WIDTH, HEADS, WORDS = 32, 2, 50257


def build(folder):
    folder.mkdir(parents=True)
    rng = np.random.default_rng(1)

    def weight(*shape):
        return (rng.standard_normal(shape) * 0.1).astype(np.float32)

    def norm(spec):
        spec.gamma, spec.beta = np.ones(WIDTH, np.float32), np.zeros(WIDTH, np.float32)

    def linear(spec, out, into):
        spec.weight, spec.bias = weight(out, into), np.zeros(out, np.float32)

    def attention(spec, joined):
        # CTranslate2 stores query, key and value fused into as few matrices as possible.
        for layer, times in zip(spec.linear, (3, 1) if joined else (1, 2, 1)):
            linear(layer, WIDTH * times, WIDTH)
        norm(spec.layer_norm)

    def feed_forward(spec):
        linear(spec.linear_0, WIDTH * 2, WIDTH)
        linear(spec.linear_1, WIDTH, WIDTH * 2)
        norm(spec.layer_norm)

    languages = sorted(_LANGUAGE_CODES)[:99]
    if "en" not in languages:
        languages[0] = "en"
    special = ["<|endoftext|>", "<|startoftranscript|>", *(f"<|{code}|>" for code in languages), "<|translate|>",
               "<|transcribe|>", "<|startoflm|>", "<|startofprev|>", "<|nospeech|>", "<|notimestamps|>",
               *(f"<|{i * 0.02:.2f}|>" for i in range(1501))]
    alphabet = sorted(pre_tokenizers.ByteLevel.alphabet())
    words = alphabet + [f"filler{i}" for i in range(WORDS - len(alphabet))]
    tokens = words + special

    spec = whisper_spec.WhisperSpec(1, HEADS, 1, HEADS)
    enc, dec = spec.encoder, spec.decoder
    enc.conv1.weight, enc.conv1.bias = weight(WIDTH, 80, 3), np.zeros(WIDTH, np.float32)
    enc.conv2.weight, enc.conv2.bias = weight(WIDTH, WIDTH, 3), np.zeros(WIDTH, np.float32)
    enc.position_encodings.encodings = weight(1500, WIDTH)
    dec.position_encodings.encodings = weight(448, WIDTH)
    norm(enc.layer_norm)
    norm(dec.layer_norm)
    attention(enc.layer[0].self_attention, True)
    feed_forward(enc.layer[0].ffn)
    attention(dec.layer[0].self_attention, True)
    attention(dec.layer[0].attention, False)
    feed_forward(dec.layer[0].ffn)
    dec.embeddings.weight = weight(len(tokens), WIDTH)
    dec.projection.weight = dec.embeddings.weight
    spec.register_vocabulary(tokens)
    first = tokens.index("<|startoftranscript|>") + 1
    spec.config.lang_ids = list(range(first, first + len(languages)))
    spec.config.suppress_ids = []
    spec.config.suppress_ids_begin = []
    spec.config.alignment_heads = [(0, 0)]
    spec.validate()
    spec.save(str(folder))

    tokenizer = Tokenizer(models.BPE({word: i for i, word in enumerate(words)}, []))
    tokenizer.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tokenizer.decoder = decoders.ByteLevel()
    tokenizer.add_special_tokens(special)
    tokenizer.save(str(folder / "tokenizer.json"))
    (folder / "preprocessor_config.json").write_text(json.dumps({"feature_size": 80}))
    return folder
