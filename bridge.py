"""Optional file interchange. Only the Preview command starts ArkLab."""
from pathlib import Path
from copy import deepcopy
import datetime
import subprocess
import json
import os
from plan import compile_plan,integer,level,ROOT

from paths import LAB,lab_ready

def plans_dir():
    if not lab_ready(LAB):return ROOT/'plans'
    folder=LAB/'plans'
    return folder if folder.is_dir() else ROOT/'plans'

def import_plan(plan):
    # ArkLab timeout limits the entire simulation, not one live wait.
    if ('timeout' in plan and 'units' in plan and
        plan.keys() <= {'stage','team','units','actions','search','enemies','timeout'} and
        all(isinstance(a,list) for a in plan.get('actions',[]))):
        plan=plan.copy()
        plan['sim_timeout']=plan.pop('timeout')
    return plan

def export_plan(plan):
    plan=import_plan(plan)
    steps=compile_plan(plan,require=False)
    if plan.get('external_ruler') and any(a.dp is not None or a.seconds is not None for a in steps):
        raise ValueError('ArkLab 使用画面格数，不能直接预演外部费用尺循环帧。请先将费用时机换成逻辑帧。')
    if plan.get('sync')=='relative':
        raise ValueError('相对轴不能直接当成关卡绝对帧。请先在轴设置改为开局同步并换算帧。')
    if plan.get('on_field'):raise ValueError('模拟需要从关卡开头提供完整部署历史')
    units=deepcopy(plan.get('units',{}))
    items=[]
    active={}
    for a in steps:
        if a.kind=='slow_point':continue
        if a.kind=='pulse' or a.cd is not None:raise ValueError('ArkLab 暂不支持过1帧或再部署计时')
        if a.kind=='wait':raise ValueError('ArkLab 暂不支持空操作，无法模拟等待费用循环的轴。')
        if not a.name:raise ValueError(f'{a.target} 没有唯一的部署记录，预演需要完整部署历史')
        if a.name.startswith('@卡片'):
            raise ValueError(f'{a.name} 仅供实操，预演前请在编辑中改为真实干员名')
        t=a.frame if a.dp is None else dict(dp=a.dp,tick=a.tick)
        item=[t,a.kind,a.name]
        if a.kind=='deploy':
            if a.face=='N':raise ValueError('ArkLab 不支持无朝向单位')
            item.extend([*a.tile,a.face])
            cfg=units.setdefault(a.name,{})
            if a.cost is not None and not any(i[1:3]==['deploy',a.name] for i in items):
                cfg.setdefault('observed',{})['cost']=a.cost
            active[a.name]=a.tile
        elif a.name not in active:
            raise ValueError('缺少 '+a.name+' 的部署记录')
        elif active[a.name]!=a.tile:
            raise ValueError(a.name+' 的选人格位与部署记录不一致，无法准确预演')
        elif a.kind=='retreat':
            del active[a.name]
        items.append(item)
    if not items:raise ValueError('轴中缺少战斗操作')
    out=dict(stage=level(plan['stage'])['stageId'],team=str(plan.get('team','114')),units=units,actions=items)
    for k in ['enemies','search']:
        if k in plan:out[k]=deepcopy(plan[k])
    if 'sim_timeout' in plan:out['timeout']=integer(plan['sim_timeout'],1,7200)
    return out

def report_plan(report,index=0,current=None,resolve=True):
    row=report['rows'][index]
    out={k:deepcopy(report[k]) for k in ('stage','units','team','enemies') if k in report}
    out['actions']=deepcopy(row['actions'])
    out['sync']='opening'
    if current and level(current['stage'])['stageId']==level(report['stage'])['stageId']:
        for k in ['cards','portraits','initial_dp','stage_initial_dp','cycle','mouse','capture','check_ready','pause_end']:
            if k in current:out[k]=deepcopy(current[k])
    if resolve and row.get('inputs'):
        records=row['inputs']
        if row.get('errors') or len(records)!=len(out['actions']):
            raise ValueError('模拟存在未执行或非法动作，不自动回填')
        for expected,(f,i,dp,mark) in enumerate(records):
            if type(i)!=int or i!=expected:raise ValueError('模拟输入序号不连续，不自动回填')
            target=out['actions'][i][0]
            if isinstance(target,int) and target!=f:
                raise ValueError('生效帧与指定帧不一致，不自动回填')
            out['actions'][i][0]=integer(f)
    compile_plan(out,False)
    return out

def resolved(plan,report):
    """Change only timings. Preserve per-action card coordinates and user data."""
    best=report_plan(report)
    payload=export_plan(plan)
    if (payload['actions']!=report['rows'][0]['actions'] or
        payload['stage']!=level(report['stage'])['stageId'] or
        any(payload.get(k,{})!=report.get(k,{}) for k in ('team','units','enemies'))):
        raise ValueError('当前草稿和本次模拟动作不一致，请重新模拟')
    if not report['rows'][0].get('inputs'):raise ValueError('没有模拟生效帧')
    out=deepcopy(plan)
    actions=(a for a,s in zip(out['actions'],compile_plan(out,False),strict=True) if s.kind!='slow_point')
    for a,b in zip(actions,best['actions'],strict=True):
        if isinstance(a,dict):a['at']=b[0]
        else:a[0]=b[0]
    return out

def save(data,path):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')

def preview(plan):
    if not lab_ready(LAB):raise ValueError("请先在路径设置中配置 ArkLab")
    payload=export_plan(plan)
    dest=ROOT/'local'/datetime.datetime.now().strftime('sim-%Y%m%d-%H%M%S-%f')
    dest.mkdir(parents=True,exist_ok=True)
    save(payload,dest/'plan.json')
    save(plan,dest/'axis.json')
    python=LAB/'.venv/Scripts/python.exe'
    if not python.is_file() or not (LAB/'battle.py').is_file():
        raise FileNotFoundError(f'没有找到 ArkLab 的 battle.py 或 Python 环境，请检查 config/paths.json 或 ARKLAB_ROOT。当前路径 {LAB}')
    proc=subprocess.run([str(python),'-X','utf8','battle.py',str(dest/'plan.json'),'--trace','--output',str(dest/'report.json'),'--html',str(dest/'replay.html')],
        cwd=LAB,capture_output=True,encoding='utf8',errors='replace',timeout=180,creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode:raise RuntimeError((proc.stderr or proc.stdout)[-1000:])
    result=json.loads((dest/'report.json').read_text(encoding='utf8'))
    return dest,result
