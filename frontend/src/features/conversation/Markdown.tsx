import { memo, useMemo } from "react";
import DOMPurify from "dompurify";
import { Marked } from "marked";

const markup = new Marked();
const entities: Record<string, string> = {"&":"&amp;","<":"&lt;",">":"&gt;"};
markup.use({renderer:{
  html: ({text}) => text.replace(/[&<>]/g, character => entities[character]),
}});

export const Markdown = memo(function Markdown({text}: {text:string}) {
  const html = useMemo(() => DOMPurify.sanitize(markup.parse(text,{async:false}), {
    USE_PROFILES: {html:true},
    FORBID_TAGS: ["img","input","form","button","style","iframe"],
    FORBID_ATTR: ["style", "id", "name"],
  }), [text]);
  return <div className="markdown" dangerouslySetInnerHTML={{__html:html}}/>;
});
