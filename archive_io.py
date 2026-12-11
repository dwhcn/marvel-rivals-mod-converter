"""Read and rebuild standard, unsigned UE5.3 cosmetic IoStore packages."""
from pathlib import Path
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
import urllib.request
import zipfile


class ConversionError(Exception):
    pass


def require(test, message):
    if not test:
        raise ConversionError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def hash_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def run(args, cwd=None, timeout=480, env=None):
    proc = subprocess.run([str(x) for x in args], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=timeout)
    out = proc.stdout.decode("utf-8", "replace")
    if proc.returncode:
        raise ConversionError(Path(args[0]).name+" "+str(args[1])+"　"+out.strip()[-900:])
    return out


CODEC = "oo2core_9_win64.dll"
CODEC_SHA = "6f5d41a7892ea6b2db420f2458dad2f84a63901c9a93ce9497337b16c195f457"
CODEC_URL = ("https://raw.githubusercontent.com/WorkingRobot/OodleUE/main/Engine/Source/"
             "Programs/Shared/EpicGames.Oodle/Sdk/2.9.10/win/redist/"+CODEC)


class Helpers:
    def __init__(self, root, codec=None, log=lambda _: None):
        self.log = log
        self.local = codec
        self.folder = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))/"RivalsModConverter"/"tools-1"
        self.folder.mkdir(exist_ok=True, parents=True)
        manifest = read_json(root/"tools"/"checksums.json")
        for name in ("retoc.exe", "retoc-rivals-cli.exe"):
            source, dest = root/"tools"/name, self.folder/name
            if not dest.is_file() or hash_file(dest) != manifest[name]:
                require(source.is_file() and hash_file(source) == manifest[name], "工具文件不完整。请重新解压工具包。")
                with tempfile.NamedTemporaryFile(dir=self.folder, delete=False) as f:
                    temp = Path(f.name)
                try:
                    shutil.copyfile(source, temp)
                    os.replace(temp, dest)
                finally:
                    temp.unlink(missing_ok=True)
        self.rt, self.game_reader = self.folder/"retoc.exe", self.folder/"retoc-rivals-cli.exe"
        self.packaged_codec = root/"tools"/CODEC
        self.codec_ready = False

    def codec(self):
        if self.codec_ready:
            return
        dest = self.folder/CODEC
        if dest.is_file() and hash_file(dest) == CODEC_SHA:
            self.codec_ready = True
            return
        with tempfile.NamedTemporaryFile(dir=self.folder, delete=False) as f:
            temp = Path(f.name)
        try:
            local = next((p for p in (self.local, self.packaged_codec) if p and p.is_file() and hash_file(p)==CODEC_SHA), None)
            if local:
                shutil.copyfile(local, temp)
            else:
                self.log("首次读取压缩包，正在下载并校验 Oodle 解码组件（约 0.6 MB）…")
                try:
                    with urllib.request.urlopen(CODEC_URL, timeout=20) as response:
                        temp.write_bytes(response.read(2*1024*1024))
                except (OSError, ValueError):
                    ps = Path(os.environ.get("SystemRoot","C:/Windows"))/"System32/WindowsPowerShell/v1.0/powershell.exe"
                    env = dict(os.environ, RIVALS_CODEC_URL=CODEC_URL, RIVALS_CODEC_TEMP=str(temp))
                    run([ps, "-NoProfile", "-NonInteractive", "-Command",
                         "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; "
                         "(New-Object Net.WebClient).DownloadFile($env:RIVALS_CODEC_URL,$env:RIVALS_CODEC_TEMP)"], self.folder, 50, env)
            require(hash_file(temp)==CODEC_SHA, "Oodle 组件的 SHA-256 不匹配。")
            os.replace(temp,dest)
            self.codec_ready=True
        except (OSError, subprocess.SubprocessError, ConversionError) as err:
            raise ConversionError("解码组件未就绪。可将说明中对应版本的 oo2core_9_win64.dll 放在工具的 tools 文件夹后重试。 "+str(err))
        finally:
            temp.unlink(missing_ok=True)

    def command(self, *args, reader=False):
        return run([self.game_reader if reader else self.rt, *args], self.folder)

    def verify(self, toc):
        log=self.command("verify",toc).lower()
        require("verified" in log and "failed" not in log, "容器数据校验未通过。")


class Rules:
    def __init__(self, file):
        with zipfile.ZipFile(file) as z:
            self.data=json.loads(z.read("rules.json"))
            require(self.data.get("schema")==1, "规则包版本不受支持。")
            self.blobs={name[5:]:z.read(name) for name in z.namelist() if name.startswith("data/")}
        require(all(sha(b)==h for h,b in self.blobs.items()), "规则包数据损坏。")


def u32(buf, pos):
    return struct.unpack_from("<I",buf,pos)[0]


def toc_info(toc):
    size=toc.stat().st_size
    require(144<=size<=256*1024*1024, "目录文件大小异常。")
    data=toc.read_bytes()
    require(data[:16]==b"-==--==--==--==-" and data[16]==5 and u32(data,20)==144, "仅支持 UE5.3 IoStore v5 容器。")
    require(not data[80]&2, "此容器带有加密标记。当前规则支持普通 IoStore 外观包。")
    require(not data[80]&4, "此容器带有签名标记。当前规则支持普通 IoStore 外观包。")
    require(data[80] in (8,9) and not any(data[64:80]), "此容器的索引标记或密钥标识不属于已验证的普通外观包格式。")
    require(u32(data,52)==1, "分卷容器需要作者处理。")
    n,nb,nm,bs=u32(data,24),u32(data,28),u32(data,36),u32(data,44)
    require(0<n<500000 and 0<nb<2000000 and 0<=nm<=16 and 4096<=bs<=16*1024*1024
            and u32(data,32)==12 and u32(data,40)==32, "容器表超出支持范围。")
    a=144+n*12
    i=a+n*10
    b=i+(u32(data,84)+u32(data,96))*4
    method=b+nb*12
    tail=method+nm*32
    require(tail+u32(data,48)<=len(data), "容器索引不完整。")
    ids=[data[144+k*12:156+k*12] for k in range(n)]
    off={k:(int.from_bytes(data[a+j*10:a+j*10+5],"big"),int.from_bytes(data[a+j*10+5:a+j*10+10],"big")) for j,k in enumerate(ids)}
    require(len(off)==n, "容器中存在重复资源 ID。")
    return dict(header=bytearray(data[:144]),ids=ids,off=off,seeds=data[i:b],table=data[b:method],nblocks=nb,
                methods=data[method:tail],bs=bs,tail=data[tail:],logical=data[56:64])


def parse_store(data):
    require(len(data)>=24, "容器的资源引用表损坏。")
    magic,version,container,n=struct.unpack_from("<IIQI",data)
    require(magic==0x496f436e and version==3 and n<500000 and 24+8*n<=len(data), "不支持此资源引用表版本。")
    ids=struct.unpack_from("<%dQ"%n,data,20)
    size=u32(data,20+n*8)
    b=24+n*8
    require(16*n<=size<=len(data)-b-20 and not any(data[b+size:]), "含有此版本未支持的额外重定向表。")
    table=data[b:b+size]
    result={}
    for idx,key in enumerate(ids):
        at=idx*16
        row=[]
        for delta,width in ((0,8),(8,20)):
            count,offset=struct.unpack_from("<II",table,at+delta)
            start=at+delta+offset
            require(not count or (16*n<=start and start+count*width<=len(table)), "资源引用范围无效。")
            row.append(table[start:start+count*width] if count else b"")
        result[key]=row
    require(len(result)==n, "资源引用表含有重复条目。")
    return container,result


def make_store(container, rows):
    ids=sorted(rows)
    body=bytearray(16*len(ids))
    for i,key in enumerate(ids):
        for j,width in enumerate((8,20)):
            raw=rows[key][j]
            require(len(raw)%width==0, "引用条目长度错误。")
            if raw:
                pos=i*16+j*8
                struct.pack_into("<II",body,pos,len(raw)//width,len(body)-pos)
                body.extend(raw)
    data=struct.pack("<IIQI",0x496f436e,3,container,len(ids))+struct.pack("<%dQ"%len(ids),*ids)+struct.pack("<I",len(body))+body+bytes(20)
    return data+bytes(-len(data)%16)


def split_head(data):
    require(len(data)>=52, "资源头不完整。")
    n=u32(data,4)
    require(52<=n<=len(data), "不支持此资源头。")
    return n


def describe(off, packed, raw, method):
    return off.to_bytes(5,"little")+packed.to_bytes(3,"little")+raw.to_bytes(3,"little")+bytes([method])


def repack(source, raw, plain, final, changed, tools):
    """Reuse original compression blocks for every unchanged, aligned chunk."""
    tools.command("pack-raw",raw,plain)
    old=toc_info(source)
    new=toc_info(plain)
    bs=old["bs"]
    offsets=[]
    blocks=[]
    used=False
    with source.with_suffix(".ucas").open("rb") as before, final.with_suffix(".ucas").open("wb") as out:
        for cid in new["ids"]:
            size=new["off"][cid][1]
            offsets.append((len(blocks)*bs).to_bytes(5,"big")+size.to_bytes(5,"big"))
            current=old["off"].get(cid)
            group=[]
            if current and cid.hex() not in changed:
                at,sz=current
                require(sz==size,"未修改资源的大小发生变化。")
                if at%bs==0:
                    start=at//bs
                    group=[old["table"][j*12:j*12+12] for j in range(start,start+math.ceil(size/bs))]
            sizes=[int.from_bytes(q[8:11],"little") for q in group]
            if group and all(len(q)==12 for q in group) and sum(sizes)==size and all(x==bs for x in sizes[:-1]):
                for q,sz in zip(group,sizes):
                    pos=int.from_bytes(q[:5],"little")
                    packed=int.from_bytes(q[5:8],"little")
                    before.seek(pos); data=before.read(packed)
                    require(len(data)==packed and q[11]<=len(old["methods"])//32,"原包压缩块不完整。")
                    blocks.append(describe(out.tell(),packed,sz,q[11]))
                    out.write(data);out.write(bytes(-out.tell()%16))
                    used|=bool(q[11])
            else:
                with (raw/"chunks"/cid.hex()).open("rb") as chunk:
                    while data:=chunk.read(bs):
                        blocks.append(describe(out.tell(),len(data),len(data),0))
                        out.write(data);out.write(bytes(-out.tell()%16))
    header=new["header"]
    header[56:64]=old["logical"]
    methods=old["methods"] if used else b""
    for p,v in [(28,len(blocks)),(36,len(methods)//32),(44,bs)]:
        struct.pack_into("<I",header,p,v)
    header[80]=9 if used else 8
    final.write_bytes(header+b"".join(new["ids"])+b"".join(offsets)+new["seeds"]+b"".join(blocks)+methods+new["tail"])
    shutil.copyfile(source.with_suffix(".pak"),final.with_suffix(".pak"))
    tools.verify(final)
