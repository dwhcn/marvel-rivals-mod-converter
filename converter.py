"""One-click offline conversion of S11.5 costume and UI assets."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid

from archive_io import (ConversionError, Helpers, Rules, hash_file, make_store, parse_store,
                        read_json, repack, require, sha, split_head, toc_info, write_json)

ROOT = Path(__file__).resolve().parent
EXTS = (".utoc", ".ucas", ".pak")
LINE = re.compile(r'^.+?\s+([0-9a-f]{24})\s+([0-9a-f]{64})\s+(\w+)\s+(\d+)\s+(.+?)\s+(".*")$')
STATUS = {"fixed":"已转换", "verified":"与已验证版本相同", "current":"匹配的资源已经适配",
          "unknown":"没有匹配的规则", "partial":"部分资源需要作者处理", "incomplete":"缺少配套文件",
          "excluded":"游戏容器，跳过", "error":"未转换，见原因"}


def steam_paks():
    roots = [Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))/"Steam"]
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            roots.insert(0, Path(winreg.QueryValueEx(key, "SteamPath")[0]))
    except OSError:
        pass
    for r in list(roots):
        cfg = r/"steamapps/libraryfolders.vdf"
        if cfg.is_file():
            roots.extend(Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s*"([^"]+)"', cfg.read_text("utf-8", errors="replace")))
    roots.extend(Path(d+":/steam") for d in "CDEFG")
    for r in dict.fromkeys(roots):
        p = r/"steamapps/common/MarvelRivals/MarvelGame/Marvel/Content/Paks"
        if p.is_dir():
            return p.resolve()
    return None


def find_paks(value):
    root = Path(value).resolve()
    for p in (root, root.parent, root/"MarvelGame/Marvel/Content/Paks", root/"Marvel/Content/Paks", root/"Content/Paks"):
        if p.name.lower() == "paks" and (p.parents[2]/"version.json").is_file():
            return p
    raise ConversionError("请选择 MarvelRivals 游戏目录或其中的 Content/Paks 文件夹。")


def candidates(path, game, output):
    path = Path(path).resolve(strict=True)
    if path == game:
        path = game/"~mods"
    require(path.is_file() or path.is_dir(), "输入路径不存在。")
    if path.is_file():
        require(path.suffix.lower() in EXTS, "请选择 .pak、.utoc 或 .ucas 文件。")
        return path.parent, [path.with_suffix(".utoc")]
    require(not output.is_relative_to(path), "请将输出目录放在待转换文件夹外。")
    found = set()
    for root, folders, files in os.walk(path, followlinks=False):
        base = Path(root)
        folders[:] = [n for n in folders if not n.startswith("Rivals-S115-") and (base/n).resolve().is_relative_to(path)
                      and not (base/n).is_junction() and not (base/n).is_symlink()]
        for n in files:
            f = base/n
            if f.suffix.lower() in EXTS and not f.is_symlink():
                found.add(f.with_suffix(".utoc"))
    return path, sorted(found)


def list_entries(toc, tools):
    result = {}
    for line in tools.command("list", "--hash", "--size", "--path", "--store", toc).splitlines():
        m = LINE.match(line)
        if m:
            cid, digest, typ, size, path, store = m.groups()
            result[cid] = (digest[:40], typ, int(size), path, store)
    require(set(result) == {k.hex() for k in toc_info(toc)["ids"]}, "资源目录未能完整解析。")
    return result


def signature(toc):
    return "/".join(hash_file(toc.with_suffix(ext)) for ext in EXTS)


def key(cid):
    return int.from_bytes(bytes.fromhex(cid[:16]), "little")


def store_bytes(row, field):
    return [bytes.fromhex(h) for h in row[field]]


class NativeAssets:
    def __init__(self, game, cache, tools, rule):
        self.game, self.cache, self.tools, self.rule = game, cache, tools, rule
        self.ready = set()

    def payload(self, name):
        return (self.cache/name[9:]).with_suffix(".uexp").read_bytes()

    def fetch(self, paths):
        waiting = set(paths) - self.ready
        if not waiting:
            return
        groups = defaultdict(list)
        for name in waiting:
            record = self.rule[name]
            for toc in record["tocs"]:
                if (self.game/toc).is_file():
                    groups[toc].append(name)
        for toc, names in groups.items():
            names = sorted(waiting.intersection(names))
            for i in range(0, len(names), 45):
                batch = names[i:i+45]
                args = ["unpack", self.game/toc, "--output", self.cache]
                for n in batch:
                    args.extend(("--filter", n))
                self.tools.command(*args, reader=True)
                for n in batch:
                    stock = self.cache/n[9:]
                    meta = self.rule[n]
                    payload = stock.with_suffix(".uexp")
                    if stock.is_file() and payload.is_file() and hash_file(stock)==meta["asset"] and hash_file(payload)==meta["payload"]:
                        self.ready.add(n)
                        waiting.discard(n)
        require(not waiting, "当前游戏材质与规则不一致或缺少本体资源："+", ".join(Path(n).stem for n in sorted(waiting)[:3]))


def classify(source, game, tools, rules):
    missing = [ext for ext in EXTS if not source.with_suffix(ext).is_file()]
    if missing:
        if source.with_suffix(".pak").is_file() and set(missing)=={".utoc",".ucas"}:
            return "incomplete","此处仅有 .pak。此版本支持同名 .pak、.utoc、.ucas 三件套。",None
        return "incomplete", "缺少 "+"、".join(missing), None
    if (source.parent == game or source.with_suffix(".sig").exists() or (game/source.name).is_file()
            or source.stem.lower() in {"global", "!projectgalacta_9999999_p"}):
        return "excluded", "", None
    for ext in EXTS:
        require(not source.with_suffix(ext).is_symlink(), "输入含符号链接。")
    inf = toc_info(source)
    if inf["methods"]:
        tools.codec()
    tools.verify(source)
    sig = signature(source)
    if sig in rules["verified"]:
        return "verified", "", (sig, inf, None)
    entries = list_entries(source, tools)
    return "", "", (sig, inf, entries)


def match(profile, ids, data):
    if profile:
        material_ids = set(data["profiles"][profile])
        mats = [r for r in data["materials"] if r["id"] in material_ids]
    else:
        mats = [r for r in data["materials"] if set(r["need"]) <= ids]
    return mats, [r for r in data["transforms"] if r["id"] in ids], [
        r for r in data["aliases"]+data["vectors"] if r["id"] in ids]


def process(toc, inspected, tools, rules, native, owners, temp, final):
    sig, info, before = inspected
    data, blobs = rules.data, rules.blobs
    mats, transforms, extra = match(data["baseline"].get(sig), set(before), data)
    if not any((mats, transforms, extra)):
        return "unknown", [], {}
    notes, counts = [], Counter()
    active = []
    for r in mats:
        cid = r["id"]
        if cid in before:
            if before[cid][0] != r["hash"]:
                notes.append(Path(r["path"]).stem+" 已有其他自定义材质")
            continue
        if owners.get(cid):
            if not all(v == r["hash"] for v in owners[cid]):
                notes.append(Path(r["path"]).stem+" 由另一包提供")
            continue
        active.append(r)
    if not (active or transforms or extra):
        return ("partial" if notes else "current"), notes, {}
    if active:
        tools.codec()
        native.fetch([r["path"] for r in active])
    original = temp/"raw"
    tools.command("unpack-raw", toc, original)
    manifest = read_json(original/"manifest.json")
    paths = manifest["chunk_paths"]
    chunks = original/"chunks"
    header = info["logical"].hex()+"00000006"
    require(set(before)==set(k.name for k in chunks.iterdir()) and header in before, "资源记录不一致。")
    logical, stores = parse_store((chunks/header).read_bytes())
    require(logical.to_bytes(8,"little")==info["logical"] and {key(k) for k,v in before.items() if v[1]=="ExportBundleData"}==set(stores), "资源依赖表未能完整验证。")
    changed, material_hashes = set(), {}
    def put(cid, buf, path, store):
        (chunks/cid).write_bytes(buf)
        paths[cid] = path
        if store is not None:
            stores[key(cid)] = store
        changed.add(cid)
    for r in active:
        cid = r["id"]
        put(cid, blobs[r["head"]]+native.payload(r["path"]), r["path"], store_bytes(r,"store"))
        material_hashes[cid]=r["hash"]
        counts["材质"]+=1
    for r in transforms:
        cid = r["id"]
        require(paths.get(cid)==r["path"], "资源标识与路径不一致。")
        b=(chunks/cid).read_bytes()
        new_head=blobs[r["head"]]
        new_store=store_bytes(r,"store")
        if r["kind"]=="mesh":
            k=split_head(b)
            if b[:k]==new_head and stores[key(cid)]==new_store:
                continue
            good=sha(b[:k])==r["old_head"]
            out=new_head+b[k:]
            label="模型引用"
        else:
            a,size=r["offset"],r["size"]
            foot=blobs[r["foot"]]
            if len(b)==len(new_head)+size+len(foot) and b.startswith(new_head) and b.endswith(foot) and stores[key(cid)]==new_store:
                continue
            prefix=bytearray(b[:a])
            g=r["guid"]
            if g:
                prefix[g:g+16]=bytes(16)
            rest=b[a+size:]
            good=len(rest)==r["tail_len"] and sha(rest)==r["tail"] and sha(prefix)==r["before"]
            out=new_head+b[a:a+size]+foot
            label="界面采样"
        if not good or stores[key(cid)]!=store_bytes(r,"old_store"):
            notes.append(Path(r["path"]).stem+" 的作者数据结构不同")
            continue
        put(cid,out,r["path"],new_store)
        counts[label]+=1
    for r in extra:
        cid, target=r["id"],r["to"]
        if target not in before and owners.get(target):
            notes.append(Path(r["target"]).stem+" 的目标资源已由另一个 Mod 提供")
            continue
        if "guards" in r:
            if any(k not in before or before[k][0]!=v for k,v in r["guards"].items()):
                notes.append(Path(r["path"]).stem+" 的剪影画稿不同")
                continue
            if r.get("encoding") == "s115-bc7-vector":
                from silhouette import render
                pixels = (chunks/r["bulk"]).read_bytes()
                buf = blobs[r["head"]] + render(pixels) + blobs[r["foot"]]
            else:
                buf = blobs[r["render"]]
            label="剪影"
        else:
            old=(chunks/cid).read_bytes()
            k=split_head(old)
            if sha(old[:k])!=r["old_head"] or stores[key(cid)]!=store_bytes(r,"old_store"):
                notes.append(Path(r["path"]).stem+" 不匹配此资源别名")
                continue
            companions=[j for j in before if j!=cid and j.startswith(cid[:16])]
            if target not in before and any(target[:16]+j[16:] in before or owners.get(target[:16]+j[16:]) for j in companions):
                notes.append(Path(r["target"]).stem+" 的配套数据存在冲突")
                continue
            buf=blobs[r["head"]]+old[k:]
            label="资源别名"
        if target in before:
            same=(paths.get(target)==r["target"] and (chunks/target).read_bytes()==buf and stores[key(target)]==store_bytes(r,"store"))
            if same and "guards" not in r:
                same=all(target[:16]+j[16:] in before and before[j][0]==before[target[:16]+j[16:]][0] for j in companions)
            if not same:
                notes.append(Path(r["target"]).stem+" 已有其他自定义内容")
            continue
        if "guards" not in r:
            for j in companions:
                np=str(Path(r["target"]).with_suffix(Path(paths[j]).suffix)).replace("\\","/")
                put(target[:16]+j[16:],(chunks/j).read_bytes(),np,None)
        counts[label]+=1
        put(target,buf,r["target"],store_bytes(r,"store"))
    if not changed:
        return ("partial" if notes else "current"), notes, {}
    (chunks/header).write_bytes(make_store(logical, stores))
    changed.add(header)
    write_json(original/"manifest.json",manifest)
    plain=temp/"plain"/toc.name
    built=temp/"built"/toc.name
    plain.parent.mkdir()
    built.parent.mkdir()
    repack(toc, original, plain, built, changed, tools)
    after=list_entries(built,tools)
    require(set(after)==set(paths)|{header} and all(before[k]==after[k] for k in before if k not in changed), "未修改资源的回读校验失败。")
    require(all(after[k][0]==h for k,h in material_hashes.items()), "材质回读指纹不匹配。")
    require(toc_info(built)["logical"]==info["logical"] and signature(toc)==sig, "转换期间源文件发生变化。")
    final.parent.mkdir(parents=True,exist_ok=True)
    for ext in EXTS:
        require(not final.with_suffix(ext).exists(), "输出路径已占用。")
    published=[]
    try:
        for ext in (".pak",".ucas",".utoc"):
            f=final.with_suffix(ext)
            os.replace(built.with_suffix(ext),f)
            published.append(f)
    except OSError:
        for f in published:
            f.unlink(missing_ok=True)
        raise
    return ("partial" if notes else "fixed"), notes, dict(counts)


def convert(source, game, output, codec=None, log=print, root=ROOT):
    game=find_paks(game)
    output=Path(output).expanduser().resolve()
    require(not output.is_relative_to(game), "请将输出目录放在游戏 Paks 目录外。")
    base, files=candidates(source,game,output)
    require(files, "输入中未找到 .pak、.utoc 或 .ucas。请先解压下载的 Mod。")
    rules=Rules(root/"rules.s115")
    data=rules.data
    version=read_json(game.parents[2]/"version.json").get("version")
    require(version==data["version"], "规则适用于 "+data["version"]+"，当前游戏版本为 "+str(version)+"。")
    manifest=game.parents[5]/"appmanifest_2767030.acf" if len(game.parents)>5 else None
    if manifest and manifest.is_file():
        build=re.search(r'"buildid"\s*"(\d+)"',manifest.read_text("utf-8",errors="replace"),re.I)
        require(build and build[1]==data["build"], "Steam Build 与当前规则不匹配。")
    tools=Helpers(root,Path(codec) if codec else None,log)
    run_dir=output/("Rivals-S115-"+datetime.now().strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:5])
    run_dir.mkdir(parents=True)
    report={"游戏版本":version,"规则 Build":data["build"],"游戏 Paks":str(game),"输入":str(base),"结果":[]}
    owners=defaultdict(set)
    pending=[]
    def remember(toc, status, notes, counts=None, generated=None):
        row=dict(file=str(toc.relative_to(base)),status=status,说明=list(notes),修改=counts or {})
        if toc in facial_warnings:
            row["表情提示"]=facial_warnings[toc]
        if generated:
            row["输出"]=str(generated.relative_to(run_dir))
            row["输入指纹"]=record_fingerprints[toc]
            row["输出指纹"]=signature(generated)
        report["结果"].append(row)
        log(STATUS[status]+"　"+toc.name+("　"+"；".join(notes[:2]) if notes else ""))
        if row.get("表情提示"):
            log("    对局表情可能受模型骨骼绑定影响，详见报告。")
    record_fingerprints={}
    facial_warnings={}
    facial_rules=data.get("face",{})
    known_ids={r["id"] for r in data["materials"]}|{r["to"] for r in data["aliases"]+data["vectors"]}
    for toc in files:
        try:
            status,note,record=classify(toc,game,tools,data)
            if record:
                sig,inf,rows=record
                record_fingerprints[toc]=sig
                ids={k.hex() for k in inf["ids"]}
                overlap=known_ids.intersection(ids)
                face_ids=facial_rules.keys() & ids
                if overlap or face_ids:
                    index=rows if rows is not None else list_entries(toc,tools)
                    for cid in overlap:
                        owners[cid].add(index[cid][0])
                    matched=[facial_rules[k] for k in sorted(face_ids) if index[k][0] in facial_rules[k]["hashes"]]
                    if matched:
                        facial_warnings[toc]=[v["mesh"]+" 与原版对局骨架有 "+str(v["missing"])+" 个面部骨骼名称不匹配，表情需要按角色重绑。" for v in matched]
            if status:
                remember(toc,status,[note] if note else [])
            else:
                pending.append((toc,record))
        except Exception as e:
            remember(toc,"error",[str(e)])
    with tempfile.TemporaryDirectory(dir=run_dir, prefix=".work-") as scratch:
        scratch=Path(scratch)
        cache=scratch/"native"
        cache.mkdir()
        native=NativeAssets(game,cache,tools,data["native"])
        for toc,record in pending:
            destination=run_dir/"~mods"/toc.relative_to(base)
            try:
                with tempfile.TemporaryDirectory(dir=scratch) as tmp:
                    status,notes,counts=process(toc,record,tools,rules,native,owners,Path(tmp),destination)
                remember(toc,status,notes,counts,destination if counts else None)
            except Exception as e:
                remember(toc,"error",[str(e)])
    report["统计"]=dict(Counter(r["status"] for r in report["结果"]))
    report["面部骨骼提示包数"]=sum(bool(r.get("表情提示")) for r in report["结果"])
    write_json(run_dir/"转换报告.json",report)
    txt=["S11.5 Mod 转换报告", "游戏 "+str(version)+"　Steam Build "+data["build"], "", "　".join(STATUS[k]+" "+str(v) for k,v in report["统计"].items()),""]
    for r in report["结果"]:
        txt.append(STATUS[r["status"]]+"　"+r["file"])
        txt.extend("    "+str(n) for n in r["说明"])
        txt.extend("    表情 · "+n for n in r.get("表情提示",[]))
        if r["修改"]:
            txt.append("    "+"　".join(k+" "+str(v) for k,v in r["修改"].items()))
    (run_dir/"转换报告.txt").write_text("\n".join(txt)+"\n",encoding="utf-8-sig")
    return run_dir,report


if __name__=="__main__":
    ap=argparse.ArgumentParser(description="漫威争锋 S11.5 模型与 UI Mod 转换")
    ap.add_argument("source",type=Path)
    ap.add_argument("--game",type=Path,default=steam_paks())
    ap.add_argument("--output",type=Path,required=True)
    ap.add_argument("--codec",type=Path)
    a=ap.parse_args()
    try:
        require(a.game, "请使用 --game 指定游戏目录。")
        location,report=convert(a.source,a.game,a.output,a.codec)
        print(location)
        raise SystemExit(2 if report["统计"].get("error") else 0)
    except (OSError,ConversionError) as err:
        ap.exit(1,str(err)+"\n")
