"""Offline fingerprint scoring. Desktop audio checks use only the explicitly
configured gateway. An unavailable gateway never switches to another account."""
from pathlib import Path
import sys, json, os
ROOT=Path(__file__).resolve().parent
BANK=ROOT/"offline"
sys.path[:0]=[str(ROOT),str(ROOT/"sdk")]
os.environ["OPENBLAS_NUM_THREADS"]="1"


def score(samples):
    import lmfpd
    if len(samples)!=3 or len({tuple(s["text"].split()) for s in samples})!=3:
        raise ValueError("Three distinct samples required")
    detector=lmfpd.load(source=str(BANK))
    result=detector.analyze(samples,strict=True)
    if result.get("decision")!="scored" or result.get("used_outputs")!=3:
        raise ValueError("Unscorable")
    return result["prediction"],result["probability"]


def evaluate(samples,probe=lambda:"unverified_provider"):
    pred,confidence=score(samples)
    out={"prediction":pred,"confidence":confidence,"audio":"not_triggered","verdict":"uncertain"}
    if pred in ("gpt-6.2-astra","gpt-6.2-sol"):
        try:
            out["audio"]=probe()
        except Exception:
            out["audio"]="unavailable"
        out["verdict"]={"accepted":"conflicting","rejected":"audio_rejected","rerouted":"rerouted"}.get(out["audio"],"uncertain")
    elif pred=="gpt-6.3-astra":
        floor=float(os.getenv("ASTRA_MIN_CONFIDENCE","0"))
        if not 0<=floor<=1:raise ValueError("Invalid minimum score")
        out["verdict"]="consistent" if confidence is not None and confidence>=floor else "low_confidence"
    return out


if __name__=="__main__":
    try:
        import codex_provider
        data=json.load(sys.stdin)
        # Numeric scoring never initiates a second probe.
        if data["samples"] is None:
            result={"audio":codex_provider.audio(data["context"])}
        else:
            result=evaluate(data["samples"],lambda:data["context"].get("audio","not_triggered"))
    except Exception:
        result={"prediction":None,"confidence":None,"audio":"not_triggered","verdict":"unscorable"}
    print(json.dumps(result))
