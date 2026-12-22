// Юнит-тесты для evaluateExpression/evalFlat (извлекаются из public/index.html)
const fs = require('fs');
const path = require('path');

const html = fs.readFileSync(path.join(__dirname, 'public', 'index.html'), 'utf8');
const m = html.match(/\/\/ --- PURE-START ---[^\n]*\n([\s\S]*?)\/\/ --- PURE-END ---/);
if (!m) { console.error('PURE-блок не найден'); process.exit(1); }

const factory = new Function(m[1] + '\nreturn { evaluateExpression, evalFlat, applyOp };');
const { evaluateExpression } = factory();

let passed = 0, failed = 0;
function check(label, cond, extra) {
  if (cond) { passed++; }
  else { failed++; console.error('ПРОВАЛ: ' + label + (extra !== undefined ? ' — ' + JSON.stringify(extra) : '')); }
}

function t(raw, expectedValue, expectedErrorPart, expectedActions, expectedSteps) {
  const r = evaluateExpression(raw);
  if (expectedValue !== undefined) check(`значение «${raw}»`, r.value === expectedValue, r);
  if (expectedErrorPart != null) check(`ошибка «${raw}»`, Boolean(r.error) && r.error.includes(expectedErrorPart), r);
  else check(`без ошибки «${raw}»`, r.error === null, r);
  if (expectedActions !== undefined) check(`действия «${raw}»`, r.actions === expectedActions, r);
  if (expectedSteps !== undefined) check(`шаги «${raw}»`, JSON.stringify(r.steps) === JSON.stringify(expectedSteps), r.steps);
  return r;
}

// приоритет операций
t('2+3*4', 14, null, 2, ['2+3×4', '2+12', '14']);
t('9-4+2', 7, null, 2, ['9−4+2', '5+2', '7']);
t('9+4-2', 11, null, 2, ['9+4−2', '13−2', '11']);
t('2*3*4', 24, null, 2, ['2×3×4', '6×4', '24']);
t('8÷2+2', 6, null, 2, ['8÷2+2', '4+2', '6']);

// скобки
t('(5+3)*2-7', 9, null, 3, ['(5+3)×2−7', '8×2−7', '16−7', '9']);
t('(5+3)*(2+7)', 72, null, 3); // 8 × 9
t('((2+3)*4)', 20, null, 2, ['((2+3)×4)', '(5×4)', '20']);
t('(9-4)*2', 10, null, 2);

// нормализация ASCII
t('5*3', 15, null, 1);
t('9/3', 3, null, 1);
t('5-3', 2, null, 1);

// отрицательные и дробные
const neg = t('3-5*2', -7, null, 2);
check('отрицательный в шагах', neg.steps[neg.steps.length - 1] === '(−7)', neg.steps);
const frac = t('8÷3', 8 / 3, null, 1);

// одиночное число
t('9', 9, null, 0, ['9']);

// ошибки
t('', undefined, 'пусто');
t('12+3', undefined, 'многозначное');
t('5+', undefined, 'операция в конце');
t('+5', undefined, 'должно начинаться с цифры');
t('(5+3', undefined, 'не закрыта');
t('5+3)', undefined, 'лишняя');
t('8÷0', undefined, 'деление на ноль');
t('(8÷0)', undefined, 'деление на ноль');
t('()', undefined, 'пустые скобки');
t('2(3)', undefined, 'некорректное');
t('5++3', undefined, 'некорректное');
t('5 3', undefined, 'многозначное'); // пробелы убираются → 53
t('5a', undefined, 'не разрешён');

console.log(`\nПройдено: ${passed}, провалено: ${failed}`);
process.exit(failed ? 1 : 0);