'use strict';
(function(root){
  const M=root.P1SAppearance;
  function mount(host,onChange){
    const themeGroup=document.createElement('fieldset');themeGroup.className='pw-appearance-section';
    const legend=document.createElement('legend');legend.textContent='Color';themeGroup.appendChild(legend);
    const themeGrid=document.createElement('div');themeGrid.className='pw-theme-grid';themeGroup.appendChild(themeGrid);
    for(const theme of M.themes){
      const button=document.createElement('button');button.type='button';button.className='pw-theme-choice';button.dataset.themeChoice=theme.id;
      button.setAttribute('aria-label',theme.name+' — '+theme.description);button.title=theme.description;
      const swatch=document.createElement('span');swatch.className='pw-theme-swatch';swatch.dataset.theme=theme.id;swatch.setAttribute('aria-hidden','true');
      for(const name of ['rail','header','main','small','line']){const part=document.createElement('i');part.className='swatch-'+name;swatch.appendChild(part);}
      const name=document.createElement('strong');name.textContent=theme.name;
      const check=document.createElement('span');check.className='pw-choice-check';check.textContent='✓';check.setAttribute('aria-hidden','true');
      button.append(swatch,name,check);button.addEventListener('click',()=>onChange({theme:theme.id}));themeGrid.appendChild(button);
    }
    const fontGroup=document.createElement('fieldset');fontGroup.className='pw-appearance-section';
    const fontLegend=document.createElement('legend');fontLegend.textContent='Typography';fontGroup.appendChild(fontLegend);
    const fontGrid=document.createElement('div');fontGrid.className='pw-font-grid';fontGroup.appendChild(fontGrid);
    for(const font of M.fonts){
      const button=document.createElement('button');button.type='button';button.className='pw-font-choice';button.dataset.fontChoice=font.id;button.dataset.font=font.id;
      const sample=document.createElement('span');sample.className='pw-font-sample';sample.textContent='Aa';sample.setAttribute('aria-hidden','true');
      const copy=document.createElement('span'),name=document.createElement('strong'),description=document.createElement('small');name.textContent=font.name;description.textContent=font.description;copy.append(name,description);
      const check=document.createElement('span');check.className='pw-choice-check';check.textContent='✓';check.setAttribute('aria-hidden','true');button.append(sample,copy,check);
      button.addEventListener('click',()=>onChange({font:font.id}));fontGrid.appendChild(button);
    }
    host.replaceChildren(themeGroup,fontGroup);
    return {render(value){
      const prefs=M.normalize(value);
      host.querySelectorAll('[data-theme-choice]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.themeChoice===prefs.theme)));
      host.querySelectorAll('[data-font-choice]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.fontChoice===prefs.font)));
    }};
  }
  root.P1SAppearanceControls={mount};
})(globalThis);
