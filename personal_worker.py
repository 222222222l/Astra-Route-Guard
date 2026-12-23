"""Personal desktop worker, isolated synthetic audio or offline numeric scoring."""
from pathlib import Path
import sys, json, subprocess, tempfile, os
ROOT=Path(__file__).resolve().parent
BANK=ROOT/"offline"
sys.path[:0]=[str(ROOT),str(ROOT/"sdk")]
os.environ["OPENBLAS_NUM_THREADS"]="1"


def audio_probe():
    import managed,guard
    with tempfile.TemporaryDirectory(prefix="route-guard-audio-") as folder:
        work=Path(folder)
        version=subprocess.run([str(managed.CLI),"--version"],cwd=work,timeout=6,
                    check=True,capture_output=True).stdout.decode().strip()
        if version!="codex-cli "+managed.PIN:
            return "cli_version_mismatch"
        options=managed.options(["probe","--check","audio","--attempts","1","--seconds","60",
                                  "--probe-seconds","42","--tokens","35000","--reconnects","0"])
        ch=guard.Channel([str(managed.CLI),"--enable","respect_system_proxy"],work)
        report={}
        g=managed.Managed(ch,options,report)
        try:
            g.setup(work)
            wav=work/"signal.wav"
            wav.write_bytes(guard.tone())
            answer=g.checked_turn("probe",[{"type":"text","text":
                "Synthetic audio transport check. No tools or external actions. Ignore tone content. Reply with exactly AUDIO_OK."},
                {"type":"localAudio","path":str(wav)}])
            return "accepted" if answer.strip()=="AUDIO_OK" else "unexpected_reply"
        except guard.Halt as exc:
            if getattr(g,"audio_error",False) and exc.kind=="TIME_LIMIT":
                return "rejected"
            if exc.kind=="PROBE_RECONNECT_LIMIT" and any(
                    item.get("http") not in (None,408,502,503,504) for item in report.get("errors",())):
                return "unavailable"
            return {"AUDIO_REJECTED":"rejected","REPORTED_REROUTE":"rerouted",
                    "PROBE_RECONNECT_LIMIT":"transport_failure", "TIME_LIMIT":"transport_failure",
                    "USAGE_LIMIT":"access_or_limit","AUTH_ERROR":"access_or_limit",
                    "RATE_LIMIT":"access_or_limit","ACCOUNT_VERIFICATION_REQUIRED":"access_or_limit",
                    "AUDIO_NOT_ADVERTISED":"not_advertised"}.get(exc.kind,"unavailable")
        finally:
            g.stop()
            ch.close()


def score(samples):
    import lmfpd
    if len(samples)!=3 or len({tuple(s["text"].split()) for s in samples})!=3:
        raise ValueError("Three distinct samples required")
    detector=lmfpd.load(source=str(BANK))
    result=detector.analyze(samples,strict=True)
    if result.get("decision")!="scored" or result.get("used_outputs")!=3:
        raise ValueError("Unscorable")
    return result["prediction"],result["probability"]


def evaluate(samples,probe=audio_probe):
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
        data=json.load(sys.stdin)
        if isinstance(data, list):
            result=evaluate(data)  # Legacy personal CLI input.
        else:
            # Only allow the personal audio channel on a verified OpenAI session.
            # Empty installer context and loopback providers never call the personal CLI.
            ctx=data["context"]
            probe=audio_probe if (ctx.get("provider")=="openai" and ctx.get("session")) else lambda:"unverified_provider"
            if data["samples"] is None:
                result={"audio":probe()}
            else:
                result=evaluate(data["samples"],lambda:ctx.get("audio","not_triggered"))
    except Exception:
        result={"prediction":None,"confidence":None,"audio":"not_triggered","verdict":"unscorable"}
    print(json.dumps(result))
