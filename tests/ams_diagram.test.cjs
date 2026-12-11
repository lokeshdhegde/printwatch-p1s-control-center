'use strict';

const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { runInNewContext } = require('node:vm');
const { test } = require('node:test');
const remaining = require('../app/static/filament-remaining.js');

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.textContent = '';
    this.dataset = {};
    this.attributes = {};
    this.classList = { toggle() {} };
    const properties = new Map();
    this.style = {
      getPropertyValue: name => properties.get(name) || '',
      setProperty: (name, value) => properties.set(name, value)
    };
  }

  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, listener) { this[name] = listener; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  cloneNode() {
    const clone = new Element(this.tag);
    clone.attributes = { ...this.attributes };
    return clone;
  }
}

const windowStub = { P1SFilamentRemaining: remaining };
runInNewContext(readFileSync(require.resolve('../app/static/ams-diagram.js'), 'utf8'), {
  window: windowStub,
  document: { createElement: tag => new Element(tag), createElementNS: (_, tag) => new Element(tag) }
});
const { mount, activity } = windowStub.P1SAMSView;

const spool = (slot, motion = 'idle') => ({
  slot, motion, present: true, active: motion === 'feeding', material: 'PLA',
  color: '#101010', remaining_g: 370, remaining_percent: 37, name: 'PLA Basic'
});

test('a live weight or selection update preserves spool and SVG animation nodes', () => {
  const host = new Element('div');
  const selections = [];
  const diagram = mount(host, address => selections.push(address));
  const unit = { id: 0, name: 'AMS 1', slots: [spool(1, 'feeding'), spool(2)] };
  diagram.render(unit, null, true, 'idle', 0);
  const [tiles, routes] = host.children;
  const [first, second] = tiles.children;
  const signal = routes.children[1];
  second.click();
  unit.slots[0].remaining_g = 360;
  diagram.render(unit, null, true, 'idle', 1);
  assert.deepEqual(selections, [1]);
  assert.equal(host.children[0].children[0], first);
  assert.equal(host.children[1].children[1], signal);
  assert.equal(first.children[2].textContent, '~360 g');
  assert.equal(second.attributes['aria-pressed'], 'true');
  assert.equal(signal.dataset.motion, 'feeding');

  unit.slots[0].motion = 'unloading';
  diagram.render(unit, null, true, 'idle', 1);
  assert.equal(signal.dataset.motion, 'unloading');

  diagram.render(unit, null, false, 'idle', 1);
  assert.equal(signal.dataset.motion, 'idle');
  assert.equal(host.dataset.motion, 'idle');
});

test('filament status identifies the reported unit and freezes stale motion', () => {
  const ams = {
    motion: 'unloading',
    units: [
      { id: 0, name: 'AMS 1', slots: [spool(1)] },
      { id: 1, name: 'AMS 2', slots: [spool(3, 'unloading')] }
    ]
  };
  assert.equal(activity(ams, true, 'RUNNING').label, 'Unloading · AMS 2 / A3');
  assert.equal(activity(ams, false, 'RUNNING').motion, 'idle');
  assert.equal(activity({ motion: 'loading', target_tray: 254 }, true, 'IDLE').label, 'Loading · External spool');
});
