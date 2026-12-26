import {test, expect} from '@playwright/test';
import {keyedRecords} from '../lib/keyed-records';

test('events sharing an attempt and identical observations retain unique identities', () => {
  const input = [
    {attempt_id:'attempt-1', event_type:'ATTEMPT_STARTED'},
    {attempt_id:'attempt-1', event_type:'TEST_EXECUTED'},
    {attempt_id:'attempt-1', event_type:'TEST_EXECUTED'},
    {metric:'unavailable'},
  ];
  const keyed = keyedRecords(input);
  expect(new Set(keyed.map(row => row.recordKey)).size).toBe(input.length);
  expect(keyedRecords(input)).toEqual(keyed);
  expect(keyedRecords([input[3], ...input.slice(0,3)]).map(row => row.recordKey).sort())
    .toEqual(keyed.map(row => row.recordKey).sort());
  expect(input.every(row => !('recordKey' in row))).toBe(true);
});
