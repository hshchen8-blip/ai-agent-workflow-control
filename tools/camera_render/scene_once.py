# 场景渲染一次（固定机位正式渲染流程，2026-10-07 定）
#   plate：环境底板（不含人物），统一 30 fps / 32 采样，单次双色彩显示合成+辉光，每个机位只渲一次
#   fg   ：逐帧前景 = 人物 + 沙发集合；茶几/杯子/猫头抱枕作遮挡（holdout），其余环境对相机不可见但仍投影；透明底；
#          32 采样；合成保留双色彩显示但去掉辉光（透明底上的辉光会成雾）；渲染区域按人物+沙发投影自动框定
# 用法：blender -b DUSK_WORK.blend -P scene_once.py -- mode=plate|fg cam=CAM_TALK_MAIN_V2 [f0= f1=] [out=目录]
import bpy,sys,time
from mathutils import Vector
from bpy_extras.object_utils import world_to_camera_view
a=sys.argv[sys.argv.index('--')+1:]; arg=lambda k,d=None: next((x.split('=',1)[1] for x in a if x.startswith(k+'=')),d)
M=arg('mode','fg'); CAM=arg('cam','CAM_TALK_MAIN_V2'); s=bpy.context.scene; s.camera=bpy.data.objects[CAM]
if M not in ('plate', 'fg'): raise ValueError('mode must be plate or fg')
if int(arg('spp','32')) != 32: raise ValueError('Production sampling is locked to 32')
if M == 'fg' and abs(s.render.fps / s.render.fps_base - 30) > 1e-6:
    raise ValueError('Compile source animation to the 30 fps timeline before rendering; changing FPS alone changes duration')
s.render.fps, s.render.fps_base = 30, 1.0
s.eevee.taa_render_samples = 32
s.eevee.use_raytracing = True
s.eevee.use_fast_gi = True
OUT=arg('out',"out")+f"/{CAM}/"
HOST=('HOST_A_MODEL','HOST_B_MODEL'); SOFA='01_Sofas_沙发'; OCC=('TS085_','PROP_Mug_','TS093_Cat_Pillow')
s.render.resolution_x,s.render.resolution_y,s.render.resolution_percentage=1920,1080,100
s.render.image_settings.file_format='PNG'
g=s.compositing_node_group
if M=='plate':
    for lc in bpy.context.view_layer.layer_collection.children:
        if lc.name in HOST: lc.exclude=True
    s.eevee.taa_render_samples=32; s.frame_set(int(arg('f0','1')))
    s.render.image_settings.color_mode='RGB'; s.render.filepath=OUT+"plate.png"; bpy.ops.render.render(write_still=True); print('PLATE',OUT); raise SystemExit
keep={o.name for c in HOST+(SOFA,) for o in bpy.data.collections[c].all_objects}
for o in s.objects:
    if o.type in ('LIGHT','CAMERA') or o.name in keep: continue
    if o.name.startswith(OCC): o.is_holdout=True
    else: o.visible_camera=False; o.visible_glossy=False   # 环境不出现在画面里，但仍挡光投影（窗框、墙在人物身上的影子）
s.render.film_transparent=True
gl=g.nodes.get('TS_Glare')
if gl:   # 跳过辉光：上游直接接到原辉光的下游
    up=gl.inputs['Image'].links[0].from_socket
    for l in list(gl.outputs['Image'].links): g.links.new(up,l.to_socket)
# 渲染区域：人物+沙发在整段帧范围内投影的包围框，外扩 4%
f0,f1=int(arg('f0','1')),int(arg('f1',str(s.frame_end)))
xs=[];ys=[]
for f in range(f0,f1+1,max(1,(f1-f0)//12 or 1)):
    s.frame_set(f); dg=bpy.context.evaluated_depsgraph_get()
    for n in keep:
        o=bpy.data.objects[n]
        if o.type!='MESH' or o.hide_render: continue
        for c in o.evaluated_get(dg).bound_box:
            p=world_to_camera_view(s,s.camera,o.matrix_world@Vector(c))
            if p.z>0: xs.append(p.x); ys.append(p.y)
mg=0.04; s.render.use_border=True; s.render.use_crop_to_border=False
s.render.border_min_x,s.render.border_max_x=max(0,min(xs)-mg),min(1,max(xs)+mg); s.render.border_min_y,s.render.border_max_y=max(0,min(ys)-mg),min(1,max(ys)+mg)
print('BORDER',[round(x,3) for x in (s.render.border_min_x,s.render.border_max_x,s.render.border_min_y,s.render.border_max_y)])
s.render.image_settings.color_mode='RGBA'; s.frame_start,s.frame_end=f0,f1; s.render.filepath=OUT+"fg/fg_"
t=[]; bpy.app.handlers.render_pre.append(lambda *x: t.append(time.time())); bpy.app.handlers.render_post.append(lambda sc,*x: print('FG',sc.frame_current,round(time.time()-t[-1],2)))
bpy.ops.render.render(animation=True)
