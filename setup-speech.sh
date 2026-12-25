#!/bin/bash
# Installs the voice that reads replies aloud: Phonon 13.3m (q8) through ptts, offline, about 90 MB.
set -euo pipefail
umask 077

here="$(dirname "$(readlink -f "$0")")"
home="${XDG_DATA_HOME:-$HOME/.local/share}/omaracle"
model="$home/phonon-13.3m-en"
old="$home/supertonic-3-tts-int8"
MODEL_REPO="gradium/phonon-13.3m-en"
MODEL_REV="fb260bbbc18775db0b85c2b736fa03b855787e84"
VOICES_REPO="gradium/phonon-voices"
VOICES_REV="6eb682034a8b7ddf8b0cc14664975b93f1bcb403"

mkdir -p "$home"
# What an older version put there may be readable by others.
chmod -R go-rwx "$home"

exec 9>"$home/setup.lock"
flock --nonblock 9 || { echo "It is being installed already." >&2; exit 1; }

parts=$(mktemp -d "$home/parts.XXXXXX")
end() {
  rm -rf "$parts"
}
trap end EXIT
trap 'exit 1' INT TERM

# The speech model is compiled for AVX2.
grep -q -m1 avx2 /proc/cpuinfo || { echo "The CPU has no AVX2, which the speech model needs." >&2; exit 1; }

# The model repos are gated on Hugging Face; sign in first.
hf_ready() {
  if [[ -n ${HF_TOKEN:-} ]]; then
    [[ $(curl --silent --output /dev/null --location --head --write-out '%{http_code}' \
      --header "Authorization: Bearer $HF_TOKEN" "https://huggingface.co/api/models/$MODEL_REPO") == 200 ]]
  else
    command -v hf >/dev/null 2>&1 && hf auth whoami >/dev/null 2>&1
  fi
}
if ! hf_ready; then
  echo "The speech model is gated on Hugging Face." >&2
  echo "Accept its terms at https://huggingface.co/$MODEL_REPO and sign in with: hf auth login" >&2
  exit 2
fi

# The Python with ptts, and the pinned model.
rm -rf "$home/venv"
uv venv --quiet --python 3.13 "$home/venv"
timeout 900 uv pip install --quiet --python "$home/venv/bin/python" --only-binary :all: --require-hashes --requirements "$here/requirements.txt"
rm -rf "$old"
mkdir -p "$model"

right() { echo "$1  $2" | sha256sum --check --status 2>/dev/null; }

# A file is right when it has the size and the checksum.
check() {
  local path=$1 size=$2 sum=$3
  [[ -f $path ]] || return 1
  [[ $(stat -c%s "$path") == "$size" ]] || return 1
  right "$sum" "$path"
}

# Download a file from the Hub, into $dest.
get() {
  local repo=$1 rev=$2 file=$3 dest=$4
  if [[ -n ${HF_TOKEN:-} ]]; then
    curl --fail --silent --show-error --location --proto "=https" --proto-redir "=https" \
      --connect-timeout 30 --speed-limit 1000 --speed-time 30 --max-time 1800 \
      --header "Authorization: Bearer $HF_TOKEN" --output "$dest" \
      "https://huggingface.co/$repo/resolve/$rev/$file"
  else
    hf download "$repo" "$file" --revision "$rev" --local-dir "$parts" --quiet
  fi
}

# A file is installed when it is already there and right.
fetch() {
  local name=$1 size=$2 sum=$3
  if check "$model/$name" "$size" "$sum"; then
    return 0
  fi
  get "$MODEL_REPO" "$MODEL_REV" "$name" "$parts/$name"
  if ! check "$parts/$name" "$size" "$sum"; then
    echo "$name: wrong checksum" >&2
    return 1
  fi
  mkdir -p "$(dirname "$model/$name")"
  mv "$parts/$name" "$model/$name"
}

# Each model file is checked, and only downloaded when it is not right.
while IFS='|' read -r name size sum; do
  fetch "$name" "$size" "$sum"
done <<FILES
config.json|4342|1f40ced22dfee63a825b9a73b9c0c6bdd0c65088a1457383e662f860e6ee3698
default-voice.safetensors|256136|6b3da6e2d796a20c51af892c482bd6509fb88267a221aff83c870843dee2a123
model.q8.gguf|22149792|76451f2ac8c4657c77ecb6001ac8679e36fb1c3b443081edda525a59c9be0923
tokenizer.json|275519|6f96d721c7f5c279af1cc91e986015b67d65b92048dd508d2a441c3b564f2f0f
tokenizer.model|65045|82e4572006d64d483317074c22c368e87779640b6f3a9dcd07b7caae32b030ce
FILES

# The voice catalog, and the English voices in it.
get "$VOICES_REPO" "$VOICES_REV" "voices.jsonl" "$parts/voices.jsonl"
if ! check "$parts/voices.jsonl" 53602 50a7de1a03d86e95fa6c490e8dda15dd74e764d3ec3f851253fa806cf2a9c5c6; then
  echo "voices.jsonl: wrong checksum" >&2
  exit 1
fi

mkdir -p "$model/voices"
while IFS='|' read -r id name size sum; do
  dest="$model/voices/$name.safetensors"
  if check "$dest" "$size" "$sum"; then
    continue
  fi
  file="voices/$id.safetensors"
  get "$VOICES_REPO" "$VOICES_REV" "$file" "$parts/$file"
  if ! check "$parts/$file" "$size" "$sum"; then
    echo "$file: wrong checksum" >&2
    exit 1
  fi
  mv "$parts/$file" "$dest"
done <<FILES
X6NceqF285Gr04gb|Alfie|256136|4de75497fff3030168e8aa6dca23ffeb332b1bc8c25d0bf3507ceadac953ae9c
dGyGDKo2osj7h3s7|Azgorath|256136|83900e020c14946426614c6553c5a138ba6277e1aaa69832223bd0f0f8b73893
D6COLz20Hw7uh3UK|Brooklyn|256136|b7bf782fc1bc8b4f6200becee34d2b40f97a11bdcea0d0385e0880a3d70fda8f
gfP44RlHwr2kEwk7|Bryony|256136|bcc207a73b7885e45b49ab633d3377a10158292e3a7cef9cd6764ad107f1cb9b
xPDpsV3F592srkjA|Captain Silas Blackwater|256136|a09f615b0084980ebc4076d71550bf73ccd8d4df076bbbee4a9beb523a1379d9
nGzMHMPAWGaJFHOo|Delia|256136|a0c3dcb91b2247eca56536be9ae8e8becc1c807b1136c5fe101552d6a155b24a
LMDIYE0Oa377Qh6Z|Easton|256136|45c582673cb20edb04ddcca2b5a8865ddfb0a82599efadb269021e87d20fbdd4
zUCxzrOrugTSis03|Edwin|256136|ff1d0735b8b45710462b1d1f846da040f970c6eb62c7c2f36dbfb8e5bde74f1e
y9bQqIDnyxwqK01t|Elodie-Rose|256136|21eade9d83b2e66b9364e1b6cd999a3a6704c000a71f27f34e05ace5cdfd58bb
vjFyp2BcCyTlUmYb|Everly|256136|958ea94da14f46dd48c7f64adac11ed2ad2aa45f7ccd165dfebab5272664402e
QXNr0SvkukLB4wPq|Fairy Godmother|256136|f390c09f5e279c0f2171995a534b92f5ca5c83443906879da68fc27445f89d89
cXoIXJ2llS8S0WOW|Fennick the Young Elf|256136|a05944e4c69d61d10d66f689175ba0b081930df2d77b22f04d00ac40d3d69ecb
GgfEkEJtxZR7gnpy|Freya|256136|eb3cd47418349e618408c16bea7153988b3ad04b41a6033039dd474a9a4dcd23
cYtsRSxV5q9IMehn|Grub the Ogre|256136|b30fa847686ec1eb6be8c5bea4b6a5c5076ea66c3ff053cf98210a155d8aad1e
bXwrkHhURL1VFJdG|Hadley|256136|a879938aa9a2df0a8220bdadef88137929f71e887bd91e7db205bd5fa11661d2
4SZHfMpw-p46Ywgs|Harper|256136|6b3da6e2d796a20c51af892c482bd6509fb88267a221aff83c870843dee2a123
YyKcxPG7iIgS3jsK|Hugh|256136|3169d74b47a54d1eb15e4c243f56393abe9fe90c7e1c308ecf96ee67618b152a
gDT1nz7Ie36ZhL-C|Imogen|256136|1980ab3c35fa98a25b5f3b5e643fd852e14ca8a12a4a26b06aaf1abf2a8c68b1
NIWIOv5vTi5eRMj8|Juniper|256136|444378eb06b7c492b86e8fc7d13e4db1a3c0cf3e68891a960bf6f0a41a13ef35
m9MxpY6IUGXtWp76|Lottie|256136|a906ebf17e43fded12b3d6bd077abb2df33bc86eff51c1beeb82e5d416527db3
6PWnV0Nq4wu7RVBT|Maeve|256136|56494ee67d533ad227ff0dfd0b1c13ff5aa91f1ad6e596e66c2986ba3005e844
Bla6SbVMczYnOhfK|Marlowe|256136|f739e8c4c76ee7f92e7c94a82002748c8cd22e99582ac49f7b9b94cd63786e18
gSgG5Tor0GPEnqzC|Master Aldric|256136|a83430cc022b85c83753f859f9e44f406651646dab994fced8ef7a9a88005971
40QrMVgAxFiUnP9f|Micah|256136|0de1098d1051686a138d068e83ff09deb5053328bc74ec9541a1fdb90bfc24da
d9XCyhjo4JhkHF1d|Miles|256136|eab20e4f159b48cfbc01b1885804e24f681f80e7a64f909182763a4e3361bee8
nOykTmcH9ydsGGIc|Morwenna of the Deep|256136|2ff2db91e70648623df8d42c0dcd7c336b2f14cb4362d602a20f292a4d862154
lX3LavMNdlIbgEHH|Old Mortlake|256136|d3f9429205e5906dcd3c78edaf7c9d5148c7e389e34c82c86f72f154adb5d923
uem82D50GRv2Dwma|Pippa|256136|d41a8f01d6e33450f1ce062d332914da10beee99e585dab531750706f187c48a
qIxlZ7Ei8KvWlyQH|Preston|256136|6e04b84d3ae8751b22bca0a4f63936f9cb648f4f2182b2d0788071ea1c0b68a1
CF0NgaMwHMMrHZn0|Reuben|256136|dc537478eaadc1a5257fcda2e3501ab81e14c111a5d95a5838f350db2afd0f1a
_6Aslh2DxfmnRLmP|Russell|256136|beae9e4030efce0a935fcb0f807dc0784d598bcaa87ad4aacb047436b1eaa411
y2eiKxtQo2B67deU|Sir Bramwell|256136|b3cea6789aeb58822af16ba08c4e5105d7febb840dcb67b47f426c19d1a8f209
JOW0vchyswkQUMDS|Spencer|256136|cc9ac1107b0ffce282374a19beb7bfa95847724e6b7afbac991b4ae4277d5e6d
6MFfc37kq0sBjBjy|Sterling|256136|0447c106505097813fd0101518973934e288341b187adbfb2d0bf9b4c9a0c02e
Zn7g6NxLqXlJb7Qi|Teddy|256136|baea0ea9506f3237a5ebfc61afb7c72dbd189c5603b199ef42fbb00dbda379e0
NIWoEurJHMJjyUTe|The Snow Queen|256136|bc8a8fcb95bb4f32d2d4376aa69d81b186b3ba2f8e9b6cb6a403b2b194590e85
GXaSqMEmOg12OIYb|The Thing Under the Stairs|256136|bfa37bac98aefbb9de80f792c47d01a0f9e3b94e73776169040c249c8b722759
4rdlkbxRv4m3UQTW|Tilly|256136|1825368996affd46d115dc77a8e3b0b07dbc375e86109f8e3db44897d842c079
dME3IWyZBvmh1n1q|Toby|256136|09ab315c7f4b72b4d71e66cb756184cedfb1f14d222d096e115bf95bfe7b29dc
0zLApsZfVLLNaEGl|Trevor|256136|dc1341c8937af5534e6bbcc5c0fc5e7c10312229b59061228074f93683fe2261
xO8xQo3BrB8FuI6J|Vyrmathrax the Ancient|256136|63ab4b15427844a804480a1603774262e8903dee33cb279e2749860dbfaedd10
NbpkqMVS3CJeq2j8|Zoey|256136|97c7f8c253413574406ab80dd23f49c3ebb2517163b00a9bf86b9c4cf43e7e23
FILES

# The voice metadata for the settings: the English voices only.
"$home/venv/bin/python" - "$parts/voices.jsonl" "$model/voices.json" <<'PY'
import json, sys
rows = [json.loads(line) for line in open(sys.argv[1]) if line.strip()]
voices = [{"name": row["name"], "gender": row["gender"], "locale": row["locale"], "file": "voices/%s.safetensors" % row["name"]} for row in rows if row.get("language") == "en"]
if len(voices) != 42:
  raise SystemExit("expected 42 English voices, found %d" % len(voices))
with open(sys.argv[2], "w") as out:
  json.dump(voices, out, indent=1, ensure_ascii=False)
  out.write("\n")
PY

echo "Replies can be read aloud now."
