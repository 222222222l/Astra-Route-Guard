"""Local synthetic WAV. No microphone or user input."""
import io, math, struct, wave

MODEL="gpt-6.3-astra"

def tone():
    data = io.BytesIO()
    with wave.open(data, "wb") as w:
        w.setparams((1,2,24000,0,"NONE","not compressed"))
        w.writeframes(b"".join(struct.pack("<h",int(4800*math.sin(2*math.pi*440*i/24000)))
                                for i in range(28800)))
    return data.getvalue()
