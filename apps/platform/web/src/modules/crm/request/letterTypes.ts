/** Файлы, которые EDS принимает как письмо клиента (те же, что в `ALLOWED_TYPES` CRM `domain/inbound_mail.py`). */
export const LETTER_ACCEPT =
  ".pdf,.png,.jpg,.jpeg,.gif,.webp,.tif,.tiff,.doc,.docx,.xls,.xlsx,.ppt,.pptx";

const OOXML = "application/vnd.openxmlformats-officedocument.";
export const LETTER_MIMES: ReadonlySet<string> = new Set([
  "application/pdf",
  "image/png",
  "image/jpeg",
  "image/gif",
  "image/webp",
  "image/tiff",
  "application/msword",
  "application/vnd.ms-excel",
  "application/vnd.ms-powerpoint",
  `${OOXML}wordprocessingml.document`,
  `${OOXML}spreadsheetml.sheet`,
  `${OOXML}presentationml.presentation`,
]);
