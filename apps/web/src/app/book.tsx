// An open reference manual. Each leaf uses the same curved baseline as the text.
const lines = Array.from({ length: 19 }, (_, i) => i);

export default function Book() {
  return <svg viewBox="0 0 520 370" className="manual" fill="none" aria-hidden="true">
    <defs>
      <pattern id="hatch" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(28)">
        <path d="M1 0V5" stroke="currentColor" strokeWidth=".8" />
      </pattern>
      <pattern id="dots" width="13" height="13" patternUnits="userSpaceOnUse">
        <circle cx="2" cy="2" r=".95" fill="currentColor" />
      </pattern>
      <path id="leaf" d="M42 102 Q160 67 251 133 L251 307 Q166 248 42 279Z" />
      <clipPath id="left"><use href="#leaf" /></clipPath>
    </defs>
    <g transform="rotate(-8 250 206)" stroke="currentColor" strokeLinejoin="round">
      <path fill="url(#dots)" opacity=".25" stroke="none" d="M8 80h508v218H8z" />
      <path d="M17 312 Q150 278 239 342 Q255 355 278 340 Q392 285 500 320 L472 267H46Z"
        stroke="none" fill="url(#hatch)" opacity=".45" />
      <path d="M23 122Q144 89 250 149Q367 83 483 119V310Q370 281 266 331Q250 338 233 330Q143 278 23 307Z"
        strokeWidth="3" fill="currentColor" />
      <path d="M26 125V301Q155 274 234 325Q252 332 269 325Q372 273 480 305V123"
        stroke="#fcfaf1" strokeWidth="1.3" />
      {[false, true].map(reverse => <g key={String(reverse)} transform={reverse ? "translate(502 0) scale(-1 1)" : ""}>
        <path d="M32 114L44 100L251 135V319Q156 264 32 294Z" fill="#fcfaf1" strokeWidth="2" />
        {lines.slice(0,6).map(i => <path key={i} d="M32 294 Q156 264 251 319"
          transform={"translate(" + (i * 1.7) + " " + (-i * 2.7) + ")"} strokeWidth=".85"/>)}
        <use href="#leaf" fill="#fffdf3" strokeWidth="2.4" />
        <g clipPath="url(#left)">
          <path fill="url(#hatch)" stroke="none" d="M212 95Q236 195 209 310H261V90Z" opacity=".65" />
          {lines.map(i => <path key={i} transform={"translate(0 " + i * 7.15 + ")"}
            d="M62 119 Q152 100 223 138" pathLength="100"
            strokeDasharray={i % 6 === 4 ? "59 100" : "100"} strokeWidth={i === 0 ? 3 : 1.15}
            opacity={i % 6 === 5 ? 0 : .85} />)}
          <path d="M60 119Q152 100 224 138" strokeWidth="13" stroke="var(--orange)"
            transform={reverse ? "translate(0 57)" : "translate(0 21)"} opacity=".45" />
        </g>
      </g>)}
      <path d="M299 280L299 354L317 333L332 340V268Q316 272 299 280Z"
        fill="var(--orange)" strokeWidth="1.7" />
      <path stroke="#fff4cc" d="M305 283V334L315 322L326 327V276"/>
      <path d="M251 133V316" strokeWidth="3" />
    </g>
    <g stroke="var(--orange)" strokeWidth="2">
      <path d="M110 154V58H54M376 148V30H430" strokeDasharray="4 4" />
      {[[110,154],[376,148]].map(([x,y]) => <circle key={x} cx={x} cy={y} r="5" fill="var(--orange)" />)}
      {[{x:43,y:58},{x:448,y:30}].map(({x,y},i) => <g key={x}>
        <circle cx={x} cy={y} r="18" fill="var(--paper)" />
        <text x={x} y={y+7} textAnchor="middle" stroke="none" fill="var(--rust)"
          fontFamily="var(--serif)" fontWeight="600" fontSize="21">{i+1}</text>
      </g>)}
    </g>
  </svg>;
}
