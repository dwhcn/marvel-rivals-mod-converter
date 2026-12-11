"""Windows desktop front end for the portable converter."""
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from converter import STATUS, convert, steam_paks
from install import install


def main():
    root=tk.Tk()
    root.title("漫威争锋 · Mod 转换工具")
    root.geometry("780x550")
    root.minsize(660,450)
    st=ttk.Style(root)
    st.theme_use("vista" if "vista" in st.theme_names() else "clam")
    st.configure("Title.TLabel",font=("Microsoft YaHei UI",18,"bold"))
    main=ttk.Frame(root,padding=20)
    main.pack(fill="both",expand=True)
    main.columnconfigure(1,weight=1)
    main.rowconfigure(6,weight=1)
    ttk.Label(main,text="模型与 UI Mod 转换",style="Title.TLabel").grid(row=0,column=0,columnspan=4,sticky="w")
    ttk.Label(main,text="S11.5  ·  Steam Build 27311822").grid(row=1,column=0,columnspan=4,sticky="w",pady=(0,16))
    initial=steam_paks()
    game=tk.StringVar(value=str(initial) if initial else "")
    src=tk.StringVar(value=str(initial/"~mods") if initial else "")
    out=tk.StringVar(value=str(Path.home()/"Documents"/"RivalsModResults"))
    for i,(label,val) in enumerate((("游戏目录",game),("待转换的 Mod",src),("输出目录",out)),2):
        ttk.Label(main,text=label).grid(row=i,column=0,sticky="w",padx=(0,10),pady=4)
        ttk.Entry(main,textvariable=val).grid(row=i,column=1,sticky="ew",pady=4)
        def pick(v=val):
            folder=filedialog.askdirectory(parent=root,initialdir=v.get() or None)
            if folder:
                v.set(folder)
        ttk.Button(main,text="选文件夹",command=pick).grid(row=i,column=2,padx=4)
    def pick_file():
        result=filedialog.askopenfilename(parent=root,filetypes=[("Mod 文件","*.utoc *.pak *.ucas")])
        if result:
            src.set(result)
    ttk.Button(main,text="选单个包",command=pick_file).grid(row=3,column=3)
    info=tk.StringVar(value="转换结果会写入输出目录。选择游戏的 ~mods 作为输入时，也可以安装或还原。")
    ttk.Label(main,textvariable=info,wraplength=700).grid(row=5,column=0,columnspan=4,sticky="w",pady=(10,5))
    box=tk.Text(main,wrap="word",height=8,font=("Microsoft YaHei UI",9),state="disabled",relief="solid",borderwidth=1)
    box.grid(row=6,column=0,columnspan=4,sticky="nsew")
    actions=ttk.Frame(main)
    actions.grid(row=7,column=0,columnspan=4,pady=(12,0),sticky="w")
    events=queue.Queue()
    state={"busy":False,"result":None}
    btns=[]
    def notice(msg):
        box.configure(state="normal")
        box.insert("end",msg+"\n")
        box.see("end")
        box.configure(state="disabled")
    def launch(fn):
        if state["busy"]:
            return
        state["busy"]=True
        for b in btns:
            b.state(["disabled"])
        def run():
            try:
                value=fn()
                events.put(("done",value))
            except Exception as e:
                events.put(("error",str(e)))
        threading.Thread(target=run,daemon=False).start()
    def start():
        vals=src.get().strip(),game.get().strip(),out.get().strip()
        if not all(vals):
            messagebox.showerror("目录不完整","请选择游戏、Mod 和输出目录。")
            return
        state["result"]=None
        info.set("正在读取并校验 Mod…")
        launch(lambda:convert(*vals,log=lambda msg:events.put(("log",msg))))
    def apply(restore=False):
        folder=state["result"]
        if restore:
            parent=filedialog.askdirectory(parent=root,title="选择含安装记录的 Rivals-S115 结果文件夹",initialdir=folder or out.get())
            if not parent:
                return
            folder=Path(parent)
        if not folder:
            return
        current=game.get()
        action="还原" if restore else "安装"
        if not messagebox.askokcancel(action+" Mod","将按本次转换记录"+action+"游戏 ~mods 中的文件。\n"+str(folder),parent=root):
            return
        info.set("正在"+action+"…")
        def job():
            install(folder,current,restore)
            return action+"完成"
        launch(job)
    def open_out():
        path=state["result"] or Path(out.get())
        if path.is_dir():
            os.startfile(path)
    for name,fn in (("一键转换",start),("打开结果",open_out),("备份并安装",apply),("还原原件",lambda:apply(True))):
        b=ttk.Button(actions,text=name,command=fn)
        b.pack(side="left",padx=(0,8))
        btns.append(b)
    btns[2].state(["disabled"])
    def pump():
        while not events.empty():
            typ,v=events.get()
            if typ=="log":
                notice(v)
                continue
            state["busy"]=False
            for b in btns:
                b.state(["!disabled"])
            if typ=="error":
                info.set("操作未完成")
                notice(v)
                messagebox.showerror("操作未完成",v,parent=root)
            elif isinstance(v,tuple):
                folder,report=v
                state["result"]=folder
                msg="　".join(STATUS[k]+" "+str(n) for k,n in report["统计"].items())
                if report["面部骨骼提示包数"]:
                    msg+="　表情提示 "+str(report["面部骨骼提示包数"])+" 包"
                info.set(msg)
                notice(str(folder))
                if not any(r.get("输出") for r in report["结果"]) or Path(report["输入"])!=Path(report["游戏 Paks"])/"~mods":
                    btns[2].state(["disabled"])
            else:
                info.set(v)
                notice(v)
            if state["result"] is None:
                btns[2].state(["disabled"])
        root.after(100,pump)
    def close():
        if state["busy"]:
            messagebox.showinfo("任务进行中","请等待当前文件操作结束。")
        else:
            root.destroy()
    root.protocol("WM_DELETE_WINDOW",close)
    def smoke():
        if os.environ.get("RIVALS_CONVERTER_GUI_TEST")=="1":
            root.after(300,root.destroy)
    root.after(100,pump)
    smoke()
    root.mainloop()


if __name__=="__main__":
    main()
