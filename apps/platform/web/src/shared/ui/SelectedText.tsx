import { Input } from "antd";
import type { TextAreaRef } from "antd/es/input/TextArea";
import { useEffect, useRef } from "react";

/** The text of the refusal window: focused and selected once the window is in the document. */
export function SelectedText({ label, text }: { label: string; text: string }) {
  const field = useRef<TextAreaRef>(null);
  useEffect(() => {
    // `autoFocus` is too early: the window's container is not attached to the document yet
    const timer = window.setTimeout(() => field.current?.focus({ cursor: "all" }), 0);
    return () => {
      window.clearTimeout(timer);
    };
  }, []);
  return (
    <Input.TextArea
      ref={field}
      aria-label={label}
      readOnly
      autoSize={{ minRows: 2, maxRows: 8 }}
      value={text}
      onFocus={(event) => {
        event.currentTarget.select();
      }}
    />
  );
}
