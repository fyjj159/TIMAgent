from pathlib import Path
import fitz
def label_panels(source,target):
    doc=fitz.open(source)
    p=doc[0]
    spans=[x for block in p.get_text('dict')['blocks'] for l in block.get('lines',[]) for x in l['spans']]
    old=['Deterministic checks','External evaluation','Answer excerpts','Engineering task']
    new=old[:3]+['User query (abridged)']
    selected=[]
    for t in old:
        sp,=[x for x in spans if x['text']==t]
        selected.append(sp)
        box=fitz.Rect(sp['bbox'])
        box.y0+=1;box.y1-=1
        p.add_redact_annot(box,fill=False,cross_out=False)
    p.apply_redactions(images=0,graphics=0,text=0)
    for idx,(sp,header) in enumerate(zip(selected,new)):
        font='verdanaB' if idx<2 else 'arialB'
        fontfile='C:/Windows/Fonts/'+('verdanab.ttf' if idx<2 else 'arialbd.ttf')
        x,y=sp['origin']
        color=fitz.sRGB_to_pdf(sp['color'])
        p.insert_text((x,y),chr(97+idx),fontname='arialB',fontfile='C:/Windows/Fonts/arialbd.ttf',fontsize=10.7,color=(0.0,0.345,0.35))
        p.insert_text((x+11.2,y),header,fontname=font,fontfile=fontfile,fontsize=sp['size'],color=color)
    doc.subset_fonts()
    doc.save(target,deflate=True,garbage=4)
    doc.close()
    doc=fitz.open(target)
    p=doc[0]
    orig=[x['text'] for x in spans if x['text'] not in old]
    check=[x['text'] for b in p.get_text('dict')['blocks'] for l in b.get('lines',[]) for x in l['spans']]
    assert all(s in check for s in orig),[s for s in orig if s not in check]
    p.get_pixmap(dpi=600).save(target.with_suffix('.png'))
    p.get_pixmap(dpi=142).save(target.with_name('_preview'+target.stem+'.png'))
    doc.close()
if __name__=='__main__':
    dest=Path(__file__).resolve().parent
    for i in (7,8,9):
        label_panels(dest.parents[1]/'投稿图件终版'/f'Figures/Figure{i}.pdf',dest/f'Figure{i}.pdf')

