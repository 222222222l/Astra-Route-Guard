"""Pure local challenge generation, grading and WAV synthesis."""
import io, json, math, random, re, struct, wave

MODEL="gpt-6.3-astra"

def sample(seed):
    # Three independent checks from asset calibration and incremental builds.
    rng = random.Random(seed)
    base = [rng.randrange(20, 55) for _ in range(5)]
    rows = [[n-rng.randint(0,9) for n in base] for _ in range(4)]
    k = rng.randrange(5)
    rows[0] = [n-10 for n in base]
    rows[0][k] = base[k]+1
    rng.shuffle(rows)
    eligible = [i for i,row in enumerate(rows) if all(a<=b for a,b in zip(row,base))]
    best = min(eligible,key=lambda i:(sum(rows[i]),i))
    worst = rows[best].index(max(rows[best]))
    nodes = list("ABCDEFGH")
    rng.shuffle(nodes)
    x,y,z,u,v,w,d,e = nodes
    edges = [(x,z),(z,u),(y,u),(u,w),(d,e),(v,d),(x,y)]
    rng.shuffle(edges)
    affected = {x}
    for _ in nodes:
        affected.update([b for a,b in edges if a in affected])
    expect = [best+1, worst+1, "".join(sorted(affected-{x}))]
    task = ("One isolated QA check. Use no tools, files, commands or delegation. Return only a JSON "
            "array [row_number,column_number,\"letters\"]. Rows and columns start at 1. "
            f"Baseline errors {base}. Candidate rows {rows}. Discard any row above baseline "
            "in ANY column. Of remaining rows pick lowest sum, ties first. Give its row number "
            "and the column of its largest error, ties first. Separately, in this build graph "
            f"{','.join(a+'>'+b for a,b in edges)} A>B means B depends on A. "
            f"If {x} changes, give all transitive dependents including direct ones, except {x}, "
            "as one alphabetically sorted string without spaces.")
    return task, expect

def tone():
    data = io.BytesIO()
    with wave.open(data, "wb") as w:
        w.setparams((1,2,24000,0,"NONE","not compressed"))
        w.writeframes(b"".join(struct.pack("<h",int(4800*math.sin(2*math.pi*440*i/24000)))
                                for i in range(28800)))
    return data.getvalue()

def grade(answer, expected):
    answer = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$","",answer.strip(),flags=re.I)
    try:
        a = json.loads(answer)
        return (isinstance(a,list) and len(a)==3 and type(a[0]) is type(a[1]) is int
                and a == expected)
    except (ValueError, RecursionError):
        return False
