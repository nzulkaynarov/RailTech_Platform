import { Children, type FC, Fragment, isValidElement, type ReactNode } from "react";

import { TABLET_QUERY } from "../../app/shell/useViewport";

/*
 * A window footer is written «Отмена», …, primary. A phone shows it as a column with the primary button first: the order
 * changes in the markup, so that Tab and a screen reader go the same way as the eye (ui-standard §16).
 */

function flatten(node: ReactNode): ReactNode[] {
  return Children.toArray(node).flatMap((child) =>
    isValidElement<{ children?: ReactNode }>(child) && child.type === Fragment
      ? flatten(child.props.children)
      : [child],
  );
}

export function phoneOrder(buttons: ReactNode, mobile: boolean): ReactNode {
  if (!mobile || !buttons) return buttons;
  return flatten(buttons)
    .reverse()
    .map((child, index) => <Fragment key={index}>{child}</Fragment>);
}

/** `footer` of `modal.confirm`: the same order for the two buttons of a confirmation. */
export function confirmFooter(
  _origin: ReactNode,
  { OkBtn, CancelBtn }: { OkBtn: FC; CancelBtn: FC },
): ReactNode {
  const buttons = (
    <>
      <CancelBtn />
      <OkBtn />
    </>
  );
  return phoneOrder(buttons, !window.matchMedia(TABLET_QUERY).matches);
}
