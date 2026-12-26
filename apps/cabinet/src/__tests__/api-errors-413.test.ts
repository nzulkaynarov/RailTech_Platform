import { describe, expect, it } from 'vitest';

import { apiErrorKey } from '@/api/errors';
import { PortalApiError } from '@/api/portal';
import i18n from '@/i18n';

// SEC-AUTH-1: отказ прокси по размеру тела приходит без кода — клиенту нужен текст причины.
describe('413 без тела', () => {
  it('переводится своим текстом на ru, uz и en, без числа', () => {
    const key = apiErrorKey(new PortalApiError(413, 'HTTP_413'));
    expect(key).toBe('apiErrors.PAYLOAD_TOO_LARGE');
    for (const lng of ['ru', 'uz', 'en']) {
      expect(i18n.exists(key, { lng })).toBe(true);
      expect(i18n.getFixedT(lng)(key)).not.toMatch(/\d/);
    }
  });
});
