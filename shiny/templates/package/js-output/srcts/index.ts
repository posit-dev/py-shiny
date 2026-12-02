import { LitElement, html, css, nothing } from "lit";
import { property } from "lit/decorators.js";

import { makeOutputBindingWebComponent } from "@posit-dev/shiny-bindings-core";

// What the server-side output binding will send to the client. It's important
// to make sure this matches what the python code is sending.
type Payload = { value: number };

/**
 * An example element.
 *
 * @csspart display - The span containing the value
 */
export class CustomComponentEl extends LitElement {
  static override styles = css`
    :host {
      display: block;
    }

    .container {
      border: solid 1px gray;
      padding: 16px;
      max-width: 800px;
    }
  `;

  /**
   * The value sent by the server, or `null` when the output is empty.
   */
  @property({ type: Number })
  count: number | null = null;

  // `payload` is `null` when the render function returns `None`.
  onNewValue(payload: Payload | null) {
    this.count = payload?.value ?? null;
  }

  override render() {
    // Draw nothing (not even the border) when the output is empty.
    if (this.count === null) return nothing;
    return html`
      <div class="container">
        <span part="display"> Value: ${this.count} </span>
        <slot></slot>
      </div>
    `;
  }
}

// Setup output binding. This also registers the custom element.

makeOutputBindingWebComponent<Payload>("custom-component", CustomComponentEl);
