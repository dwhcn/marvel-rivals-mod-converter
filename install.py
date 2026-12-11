"""Install or restore a verified conversion produced from the player's own ~mods."""
import contextlib
import os
from pathlib import Path
import shutil
import tempfile

from archive_io import hash_file, read_json, require, run, write_json
from converter import EXTS, find_paks, signature


def replace_copy(src, dest):
    with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".rivals-", suffix=".tmp", delete=False) as fp:
        temp=Path(fp.name)
    try:
        shutil.copyfile(src,temp)
        require(hash_file(temp)==hash_file(src),"复制校验失败。")
        os.replace(temp,dest)
    finally:
        temp.unlink(missing_ok=True)


def save_state(journal, data):
    temp=journal.with_suffix(".saving")
    write_json(temp,data)
    os.replace(temp,journal)


@contextlib.contextmanager
def exclusive(mods):
    import msvcrt
    lock=(mods.parent/".rivals-mod-converter.lock").open("a+b")
    try:
        if lock.tell()==0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
    finally:
        lock.close()


def active_game():
    exe=Path(os.environ["SystemRoot"])/"System32/tasklist.exe"
    return "marvel-win64-shipping" in run([exe,"/FO","CSV","/NH"]).lower()


def under(folder, name):
    file=(folder/name).resolve()
    require(file.is_relative_to(folder.resolve()) and file.suffix.lower() in EXTS,"安装记录中的路径无效。")
    return file


def install(location,game,restore=False,check_process=active_game):
    folder=Path(location).resolve()
    mods=find_paks(game)/"~mods"
    require(not check_process(),"请退出游戏后安装或还原。")
    report=read_json(folder/"转换报告.json")
    require(Path(report["输入"]).resolve()==mods.resolve(),"安装按钮适用于以当前游戏 ~mods 为输入的转换结果。其他来源请使用输出文件夹。")
    journal=folder/"安装记录.json"
    with exclusive(mods):
        if restore:
            require(journal.is_file(),"此结果没有安装记录。")
            state=read_json(journal)
            require(state["状态"]!="已还原","本次转换已还原。")
            require(state["目录"]==str(mods.resolve()),"记录属于另一个游戏目录。")
            for f in state["文件"]:
                dst=under(mods,f["name"])
                bak=under(folder/"原件",f["name"])
                require(bak.is_file() and hash_file(bak)==f["old"] and dst.is_file() and hash_file(dst) in (f["old"],f["new"]), "文件已被其他程序更改，无法还原 "+f["name"])
            for f in state["文件"]:
                dst=under(mods,f["name"])
                if hash_file(dst)!=f["old"]:
                    replace_copy(under(folder/"原件",f["name"]),dst)
            state["状态"]="已还原"
            save_state(journal,state)
            return
        require(not journal.exists(),"此转换结果已有安装记录。可使用「还原」或重新转换。")
        entries=[]
        for r in report["结果"]:
            if not r.get("输出"):
                continue
            target=under(mods,r["file"])
            src=under(folder,r["输出"])
            require(signature(target)==r["输入指纹"] and signature(src)==r["输出指纹"], "转换后文件发生变化："+target.name)
            for e in (".pak",".ucas",".utoc"):
                dest=target.with_suffix(e)
                new=src.with_suffix(e)
                name=str(dest.relative_to(mods))
                entries.append(dict(name=name,old=hash_file(dest),new=hash_file(new),source=str(new.relative_to(folder))))
        require(entries,"此结果中没有需要安装的文件。")
        for f in entries:
            dest=under(folder/"原件",f["name"])
            dest.parent.mkdir(parents=True,exist_ok=True)
            replace_copy(under(mods,f["name"]),dest)
            require(hash_file(dest)==f["old"],"原件在备份期间发生变化。")
        state={"目录":str(mods.resolve()),"状态":"正在安装","文件":entries}
        save_state(journal,state)
        done=[]
        try:
            for f in entries:
                dst=under(mods,f["name"])
                require(hash_file(dst)==f["old"],"安装时文件发生变化。")
                if f["old"]!=f["new"]:
                    replace_copy(under(folder,f["source"]),dst)
                    done.append(f)
            state["状态"]="已安装"
            save_state(journal,state)
        except BaseException:
            for f in reversed(done):
                dst=under(mods,f["name"])
                if hash_file(dst)==f["new"]:
                    replace_copy(under(folder/"原件",f["name"]),dst)
            state["状态"]="安装中断，请检查或还原"
            save_state(journal,state)
            raise
