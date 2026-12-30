import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderUi } from "../../test/renderUi";
import type { ClientReceives as ClientReceivesInfo } from "../api/generated/model";
import { ClientReceives } from "./ClientReceives";

const INFO: ClientReceivesInfo = {
  code: "delivery_eta_changed",
  title: "Изменился срок поставки по проекту П-1",
  attachment_pdf: false,
  recipients: [
    { name: "Азамат", address: "a@client.example", channels: ["telegram", "cabinet"] },
    { name: "Нодира", address: "n@client.example", channels: ["email"] },
  ],
  reaches_nobody: false,
};

describe("ClientReceives", () => {
  it("мессенджер «если клиент подключён» — честно, без обещания", () => {
    renderUi(
      <ClientReceives
        info={{
          ...INFO,
          recipients: [{ name: "Азамат", address: "", channels: ["telegram_if_connected"] }],
        }}
      />,
    );
    expect(screen.getByTestId("client-receives")).toHaveTextContent(
      "Азамат (Мессенджер, если клиент подключён)",
    );
  });

  it("называет заголовок, людей и каналы словами", () => {
    renderUi(<ClientReceives info={INFO} />);
    expect(screen.getByTestId("client-receives")).toHaveTextContent(
      "Клиенту уйдёт: «Изменился срок поставки по проекту П-1» — Азамат (Мессенджер, Кабинет); Нодира (письмо).",
    );
  });

  it("письмо с документом — «письмо с PDF»", () => {
    renderUi(<ClientReceives info={{ ...INFO, attachment_pdf: true }} />);
    expect(screen.getByTestId("client-receives")).toHaveTextContent("Нодира (письмо с PDF)");
  });

  it("событие, а не кнопка: «Если срок изменится…»", () => {
    renderUi(<ClientReceives ifChanged info={INFO} />);
    expect(screen.getByTestId("client-receives")).toHaveTextContent(
      /^Если срок поставки изменится, клиенту уйдёт/,
    );
  });

  it("получателей нет — так и сказано", () => {
    renderUi(<ClientReceives info={{ ...INFO, recipients: [], reaches_nobody: true }} />);
    expect(screen.getByTestId("client-receives")).toHaveTextContent(
      "Клиенту ничего не уйдёт: нет получателя.",
    );
  });

  it("описания нет — строки нет", () => {
    renderUi(<ClientReceives info={null} />);
    expect(screen.queryByTestId("client-receives")).toBeNull();
  });

  it("отметка после нашей подписи не обещается по этой кнопке", () => {
    renderUi(<ClientReceives afterSignature info={INFO} />);
    expect(screen.getByTestId("client-receives")).toHaveTextContent(
      /^После нашей подписи клиенту уйдёт: /,
    );
  });

  it("получатель — партнёр; без получателя так и сказано", () => {
    const first = renderUi(<ClientReceives partner info={INFO} />);
    expect(screen.getByTestId("client-receives")).toHaveTextContent(/^Партнёру уйдёт: /);
    first.unmount();
    renderUi(<ClientReceives partner info={{ ...INFO, recipients: [], reaches_nobody: true }} />);
    expect(screen.getByTestId("client-receives")).toHaveTextContent(
      "Партнёру ничего не уйдёт: нет получателя.",
    );
  });

  it("сообщение в группу — без поимённых получателей", () => {
    renderUi(<ClientReceives group info={{ ...INFO, recipients: [] }} />);
    expect(screen.getByTestId("client-receives")).toHaveTextContent(
      "В группу уйдёт: «Изменился срок поставки по проекту П-1» — Мессенджер.",
    );
  });
});
