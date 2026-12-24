"""Generate editable, non-executable BPMN and lightweight SVG previews."""
from pathlib import Path
from xml.etree import ElementTree as ET
import textwrap

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "bpmn"
NS = {"bpmn":"http://www.omg.org/spec/BPMN/20100524/MODEL",
      "bpmndi":"http://www.omg.org/spec/BPMN/20100524/DI",
      "dc":"http://www.omg.org/spec/DD/20100524/DC",
      "di":"http://www.omg.org/spec/DD/20100524/DI"}
for p,n in NS.items(): ET.register_namespace(p,n)
def q(p,n): return f"{{{NS[p]}}}{n}"
def sub(e,p,n,**a): return ET.SubElement(e,q(p,n),{k:str(v) for k,v in a.items()})
# Node: id, type, label, lane, column. Edges: predecessor, successor, condition.
P = [
("as-is","AS-IS · гипотеза","Магазин|Провайдер|Оператор",[
("start","startEvent","Заказ готов к оплате",0,0),("send","serviceTask","Отправить запрос",0,1),
("apply","serviceTask","Выполнить операцию",1,2),("answer","exclusiveGateway","Ответ получен?",0,3),
("record","serviceTask","Обновить статус заказа",0,4),("ok","endEvent","Статус известен",0,5),
("invest","userTask","Уточнить по реестру вручную",2,4),("uncertain","endEvent","Результат уточняется",2,5)
],[("start","send",""),("send","apply",""),("apply","answer",""),("answer","record","Да"),("record","ok",""),("answer","invest","Нет"),("invest","uncertain","")]),
("p01-authorize","P01 · Создание и авторизация","Магазин|PayFlow: команды|Провайдер|PayFlow: результаты",[
("start","startEvent","Создан заказ",0,0),("submit","userTask","Создать платёж и запросить резерв",0,1),
("validate","serviceTask","Проверить ключ и полномочия",1,2),("valid","exclusiveGateway","Команда принята?",1,3),
("reject","endEvent","Отказ без эффекта",0,4),("queue","serviceTask","Записать команду до отправки",1,4),
("auth","serviceTask","Авторизовать по ID команды",2,5),("result","exclusiveGateway","Результат определён?",1,6),
("pending","endEvent","P05: проверка статуса",1,7),("apply","serviceTask","Зафиксировать результат и событие",3,7),
("decision","exclusiveGateway","Резерв подтверждён?",3,8),("yes","endEvent","AUTHORIZED",3,9),("no","endEvent","CREATED: повтор допустим",1,9)
],[("start","submit",""),("submit","validate",""),("validate","valid",""),("valid","reject","Нет"),("valid","queue","Да"),("queue","auth",""),("auth","result",""),("result","pending","Нет"),("result","apply","Да"),("apply","decision",""),("decision","yes","Да"),("decision","no","Отказ")]),
("p02-capture-void","P02 · Финальное списание или отмена","Магазин|PayFlow: команды|Провайдер|PayFlow: результаты",[
("start","startEvent","Есть подтверждённый резерв",0,0),("act","userTask","Запросить списание или отмену",0,1),
("check","serviceTask","Заблокировать платёж; проверить сумму",1,2),("valid","exclusiveGateway","Команда допустима?",1,3),
("reject","endEvent","Конфликт / недопустима",0,4),("persist","serviceTask","Записать команду и задачу",1,4),
("psp","serviceTask","Проверить резерв и исполнить",2,5),("known","exclusiveGateway","Результат известен?",1,6),
("unknown","endEvent","P05: уточнение",0,7),("commit","serviceTask","Проверить реквизиты результата",1,7),
("success","exclusiveGateway","Успешно?",1,8),("fail","endEvent","Отказ сохранён; без проводок",0,9),("kind","exclusiveGateway","Тип команды?",1,9),
("cap","serviceTask","CAPTURE: итог, журнал и outbox",3,10),("void","serviceTask","VOID: итог и outbox без проводки",1,10),
("paid","endEvent","CAPTURED",3,11),("voided","endEvent","VOIDED",1,11)
],[("start","act",""),("act","check",""),("check","valid",""),("valid","reject","Нет"),("valid","persist","Да"),("persist","psp",""),("psp","known",""),("known","unknown","Нет"),("known","commit","Да"),("commit","success",""),("success","fail","Нет"),("success","kind","Да"),("kind","cap","CAPTURE"),("kind","void","VOID"),("cap","paid",""),("void","voided","")]),
("p03-refund","P03 · Возврат средств","Магазин|PayFlow: команды|Провайдер|PayFlow: результаты",[
("start","startEvent","Списание подтверждено",0,0),("request","userTask","Запросить возврат",0,1),("limit","serviceTask","Блокировка: учесть ожидающие возвраты",1,2),
("valid","exclusiveGateway","Лимита достаточно?",1,3),("reject","endEvent","Отказ, без эффекта",0,4),
("save","serviceTask","Выделить лимит и сохранить команду",1,4),("psp","serviceTask","Исполнить по ID операции",2,5),
("known","exclusiveGateway","Результат известен?",1,6),("pending","endEvent","P05: лимит удерживается",0,7),
("ok","exclusiveGateway","Успех?",1,7),("release","serviceTask","Освободить лимит, записать отказ",3,8),
("fail","endEvent","Возврат отклонён",3,9),("post","serviceTask","Проводка, суммы, версия и outbox",1,8),
("full","exclusiveGateway","Вся сумма возвращена?",1,9),("part","endEvent","PARTIALLY_REFUNDED",0,10),("done","endEvent","REFUNDED",1,10)
],[("start","request",""),("request","limit",""),("limit","valid",""),("valid","reject","Нет"),("valid","save","Да"),("save","psp",""),("psp","known",""),("known","pending","Нет"),("known","ok","Да"),("ok","release","Нет"),("release","fail",""),("ok","post","Да"),("post","full",""),("full","part","Нет"),("full","done","Да")]),
("p04-events","P04 · Доставка уведомления","PayFlow: доставка|Магазин|PayFlow: повтор",[
("start","startEvent","Outbox не доставлен",0,0),("send","serviceTask","Подписать и отправить событие",0,1),("recv","serviceTask","Проверить подпись, ID и версию",1,2),
("valid","exclusiveGateway","Событие принято?",1,3),("ack","serviceTask","Подтвердить 2xx (включая дубль)",1,4),("error","serviceTask","Ошибка / истёк тайм-аут",2,4),
("mark","serviceTask","Отметить доставку",0,5),("retry","serviceTask","Назначить повтор с тем же ID",2,5),("end","endEvent","Доставлено",0,6),("later","endEvent","Ожидает повторной доставки",2,6)
],[("start","send",""),("send","recv",""),("recv","valid",""),("valid","ack","Да"),("valid","error","Нет"),("ack","mark",""),("error","retry",""),("mark","end",""),("retry","later","")]),
("p05-recover","P05 · Восстановление результата","PayFlow: отправка|Провайдер|PayFlow: проверка",[
("start","startEvent","Неопределённая операция",0,0),("query","serviceTask","Сверить устойчивый ID команды",0,1),
("lookup","serviceTask","Найти операцию в своей БД",1,2),("found","exclusiveGateway","Итог найден?",1,3),
("retry","serviceTask","Повторить ту же команду / опросить",0,4),("wait","endEvent","Ожидает очередной проверки",0,5),
("check","serviceTask","Проверить реквизиты и состояние",2,4),("valid","exclusiveGateway","Согласованный результат?",2,5),
("incident","endEvent","Инцидент; финансовый эффект не меняется",2,6),("final","serviceTask","Атомарно применить ровно один раз",0,6),("end","endEvent","Подтверждённый итог",0,7)
],[("start","query",""),("query","lookup",""),("lookup","found",""),("found","retry","Нет"),("retry","wait",""),("found","check","Да"),("check","valid",""),("valid","incident","Нет"),("valid","final","Да"),("final","end","")]),
("p06-reconcile","P06 · Финансовая сверка","Финансовый оператор|PayFlow|Провайдер",[
("start","startEvent","Закрыт период сверки",0,0),("report","serviceTask","Выгрузить реестр CAPTURE и REFUND",2,1),
("upload","userTask","Импортировать дату и файл",0,2),("validate","serviceTask","Проверить формат, ID, хеш и даты",1,3),
("valid","exclusiveGateway","Импорт допустим?",1,4),("reject","endEvent","Ошибки импорта",0,5),
("compare","serviceTask","Сопоставить ID и атрибуты",1,5),("diff","exclusiveGateway","Есть расхождения?",1,6),
("match","endEvent","Реестр совпадает",1,7),("review","userTask","Разобрать расхождения",0,7),
("record","serviceTask","Записать решение без правки журнала",1,8),("end","endEvent","Решение / повтор сверки",0,9)
],[("start","report",""),("report","upload",""),("upload","validate",""),("validate","valid",""),("valid","reject","Нет"),("valid","compare","Да"),("compare","diff",""),("diff","match","Нет"),("diff","review","Да"),("review","record",""),("record","end","")])
]


SV="http://www.w3.org/2000/svg"
def se(e,n,**a): return ET.SubElement(e,n,{k.replace("_","-"):str(v) for k,v in a.items()})
def pos(n):
    _,typ,_,lane,col=n
    w,h=(156,66) if typ.endswith("Task") else ((48,48) if typ=="exclusiveGateway" else (36,36))
    return (235+col*222-w/2,80+lane*154+64-h/2,w,h)
def wrapped(svg,label,x,y,maxlen=22,fill="#22334a",size=13):
    lines=textwrap.wrap(label,maxlen,break_long_words=False,break_on_hyphens=False)
    t=se(svg,"text",x=x,y=y,fill=fill,font_size=size,text_anchor="middle",font_family="Arial, sans-serif")
    for i,line in enumerate(lines):
        se(t,"tspan",x=x,dy=0 if i==0 else size+2).text=line
def draw(filename,title,lanes,nodes,edges):
    lane_names=lanes.split("|"); nd={n[0]:n for n in nodes}
    if len(nd)!=len(nodes): raise ValueError(filename)
    all_in={k:[] for k in nd}; all_out={k:[] for k in nd}
    for i,(a,b,cond) in enumerate(edges):
        assert a in nd and b in nd and nd[a][4]<nd[b][4],(filename,a,b)
        all_out[a].append(b);all_in[b].append(a)
    for k,n in nd.items():
        typ=n[1]
        assert bool(all_in[k])==(typ!="startEvent"),(filename,k)
        assert bool(all_out[k])==(typ!="endEvent"),(filename,k)
        assert len(all_out[k])>1 if typ=="exclusiveGateway" else len(all_out[k])<=1
    defs=ET.Element(q("bpmn","definitions"),id="Definitions_"+filename,targetNamespace="https://payflow.example/bpmn")
    pr=sub(defs,"bpmn","process",id="Process",name=title,isExecutable="false")
    ls=sub(pr,"bpmn","laneSet",id="LaneSet")
    for i,name in enumerate(lane_names):
        lane=sub(ls,"bpmn","lane",id=f"Lane{i}",name=name)
        for k,_,_,l,_ in nodes:
            if l==i: sub(lane,"bpmn","flowNodeRef").text=k
    for k,typ,label,_,_ in nodes:
        el=sub(pr,"bpmn",typ,id=k,name=label)
        for i,(a,b,c) in enumerate(edges):
            if b==k: sub(el,"bpmn","incoming").text=f"Flow{i}"
            if a==k: sub(el,"bpmn","outgoing").text=f"Flow{i}"
    for i,(a,b,c) in enumerate(edges):
        kw={"id":f"Flow{i}","sourceRef":a,"targetRef":b}
        if c: kw["name"]=c
        sub(pr,"bpmn","sequenceFlow",**kw)
    diagram=sub(defs,"bpmndi","BPMNDiagram",id="Diagram")
    plane=sub(diagram,"bpmndi","BPMNPlane",id="Plane",bpmnElement="Process")
    width=235+max(n[4] for n in nodes)*222+128
    height=80+len(lane_names)*154+12
    svg=ET.Element("svg",xmlns=SV,width=str(width),height=str(height),viewBox=f"0 0 {width} {height}",role="img")
    se(svg,"title").text=title
    se(svg,"rect",width=width,height=height,fill="#f7f9fc")
    se(svg,"text",x=24,y=38,fill="#10243a",font_size=22,font_family="Arial, sans-serif",font_weight=700).text=title
    d=se(svg,"defs");arr=se(d,"marker",id="arrow",markerWidth=10,markerHeight=8,refX=9,refY=4,orient="auto")
    se(arr,"path",d="M0,0 L10,4 L0,8 Z",fill="#45617b")
    for i,name in enumerate(lane_names):
        y=80+i*154
        shape=sub(plane,"bpmndi","BPMNShape",id=f"Lane{i}_di",bpmnElement=f"Lane{i}",isHorizontal="true")
        sub(shape,"dc","Bounds",x=12,y=y,width=width-24,height=154)
        se(svg,"rect",x=12,y=y,width=width-24,height=154,fill="#ffffff" if i%2==0 else "#edf4fa",stroke="#c7d5e0")
        se(svg,"rect",x=12,y=y,width=130,height=154,fill="#e1eaf2",stroke="#c7d5e0")
        wrapped(svg,name,77,y+66,15,size=13)
    # First draw connectors so boxes cover them if necessary. A long cross-column
    # edge travels above its source lane's nodes, then enters the target.
    for i,(a,b,c) in enumerate(edges):
        x,y,w,h=pos(nd[a]);tx,ty,tw,th=pos(nd[b]);x+=w;y+=h/2;ty+=th/2
        if nd[b][4]-nd[a][4]>1:
            turny=80+nd[a][3]*154+12
            sx=x+18;ex=tx-20
            pts=[(x,y),(sx,y),(sx,turny),(ex,turny),(ex,ty),(tx,ty)]
            lx,ly=(sx+ex)/2,turny-4
        elif y==ty:
            pts=[(x,y),(tx,ty)];lx,ly=(x+tx)/2,y-9
        else:
            mid=(x+tx)/2;pts=[(x,y),(mid,y),(mid,ty),(tx,ty)]
            lx,ly=mid+28,(y+ty)/2-5
        e=sub(plane,"bpmndi","BPMNEdge",id=f"Flow{i}_di",bpmnElement=f"Flow{i}")
        for px,py in pts:sub(e,"di","waypoint",x=px,y=py)
        if c:
            lab=sub(e,"bpmndi","BPMNLabel")
            sub(lab,"dc","Bounds",x=lx-70,y=ly-10,width=140,height=20)
        se(svg,"polyline",points=" ".join(f"{px},{py}" for px,py in pts),fill="none",stroke="#45617b",stroke_width=1.6,marker_end="url(#arrow)")
        if c: wrapped(svg,c,lx,ly,24,fill="#173c60",size=11)
    for k,typ,label,_,_ in nodes:
        x,y,w,h=pos(nd[k]);s=sub(plane,"bpmndi","BPMNShape",id=k+"_di",bpmnElement=k)
        sub(s,"dc","Bounds",x=x,y=y,width=w,height=h)
        if not typ.endswith("Task"):
            lab=sub(s,"bpmndi","BPMNLabel")
            sub(lab,"dc","Bounds",x=x+w/2-84,y=y+h+7,width=168,height=42)
        if typ.endswith("Task"):
            fill="#e1f1fc" if typ=="serviceTask" else "#ffffff"
            se(svg,"rect",x=x,y=y,width=w,height=h,rx=8,fill=fill,stroke="#457295",stroke_width=1.6)
            lines=textwrap.wrap(label,20,break_long_words=False)
            wrapped(svg,label,x+w/2,y+h/2-(len(lines)-1)*7+4,20,size=12)
        elif typ=="exclusiveGateway":
            cx=x+w/2;cy=y+h/2
            se(svg,"polygon",points=f"{cx},{y} {x+w},{cy} {cx},{y+h} {x},{cy}",fill="#fff1d2",stroke="#a57929",stroke_width=1.7)
            se(svg,"path",d=f"M{cx-8},{cy-8} L{cx+8},{cy+8} M{cx+8},{cy-8} L{cx-8},{cy+8}",stroke="#a57929",stroke_width=2)
            wrapped(svg,label,cx,y+h+16,24,size=11)
        else:
            se(svg,"circle",cx=x+w/2,cy=y+h/2,r=w/2,fill="#e8f5ee",stroke="#378260",stroke_width=3 if typ=="endEvent" else 1.8)
            wrapped(svg,label,x+w/2,y+h+16,23,size=11)
    ET.indent(defs,space="  ");ET.ElementTree(defs).write(OUT/(filename+".bpmn"),encoding="utf-8",xml_declaration=True)
    ET.indent(svg,space="  ");ET.ElementTree(svg).write(OUT/(filename+".svg"),encoding="utf-8",xml_declaration=True)
if __name__=="__main__":
    OUT.mkdir(parents=True,exist_ok=True)
    for p in P:draw(*p)
    print(f"{len(P)} BPMN + SVG")
