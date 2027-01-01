"""Find the separate requests in a question, without a model.

This recognizes four explicit forms: another question, another command ("and explain …"),
another action ("how do I copy … and convert …") and another target of a plural question
("what are the URLs for … and …"). They can be joined by a word, a sign, a new sentence, a new
line or a numbered list. Any other list, such as "which status and detail", stays together and is
left to the grader.
"""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

MAX_REQUESTS = 8
FLAGS = re.IGNORECASE | re.VERBOSE
IS = r"is|are|was|were"
DO = r"can|could|do|does|did|should|will|would"
PRONOUN = r"i|we|you|it|they|this|that|these|those|there"
DET = r"the|an?|my|our|your"
# A name is capitalized or code. Code is already hidden behind this placeholder.
NAME = r"(?:(?-i:[A-Z])|\ufffc)"
# Joined clauses often continue the same request: "yields and is the default", "on a timeout
# and when the client disconnects". Only word order that asks something starts a new one.
CLAUSE = rf"""(?:
    (?:which|what|who|why|how|(?:what|who|how|where|when)s)\b
  | (?:when|where)\s+(?:{IS}|{DO})\b
  | (?:{IS})\s+(?:{PRONOUN})\b
  | (?:{DO})\s+(?:(?:{PRONOUN}|{DET})\b|{NAME})
)"""
TELL = r"(?:please\s+)?(?:explain|describe|show|list|name|give|tell)\b"
# "Name", "list" and "show" are also nouns, so inside a sentence they need an object.
COMMAND = rf"""(?:please\s+)?(?:
    (?:explain|describe)\s+\S
  | (?:show|list|name|give|tell)\s+(?:me|us|all|every|each|how|why|what|which|when|where|{DET})\b
)"""
START = rf"(?:{CLAUSE}|{COMMAND}|(?:{IS}|{DO})\s+\S)"
AND = r"(?:and|&|\+|/|plus|as\s+well\s+as)"
ITEM = r"(?:\(?\d{1,2}[.)]|[-*\u2022\u2013])"
BREAK = rf"""
    [,;]?\s+(?:{AND}|or|but)\s+(?:also\s+)?(?={CLAUSE})
  | (?:(?<=[?;])|;)\s+(?:{ITEM}\s+)?(?:(?:and|or|but|also)\s+)*(?={CLAUSE}|{TELL}|(?:{IS}|{DO})\s+\S)
    # After a question mark, anything that ends in another one is a question too.
  | (?<=\?)\s+(?:{ITEM}\s+)?(?:(?:and|or|but|also)\s+)*(?=[^?]*[\w\ufffc][^?]*\?)
  | (?P<glued>(?<=\?)(?=\w+\s)(?={START}))
  | [,;]?\s+{AND}\s+(?:(?:also|then)\s+)*(?P<command>(?={COMMAND}))
  | (?P<comma>,)?\s+{AND}\s+(?:also\s+)?(?P<subject>(?=(?:{IS}|{DO})\s))
    # "What is the URL, is it public?"
  | (?P<bare>,)\s+(?=(?:{IS}|{DO})\s+\S)
    # "Which class streams events, how do I use it?"
  | (?P<splice>,)\s+(?=(?:what|who|why|how|when|where)\s+(?:{IS}|{DO})\s+
        (?:(?:{PRONOUN}|{DET})\b|{NAME}))
    # A new sentence, a new line or a dash. These also follow background, so they only count
    # after something was asked.
  | (?P<loose>(?<=[.!])\s+|\s*\n\s*(?:{ITEM}\s+)?|\s+(?:--?|[\u2013\u2014])\s+)
        (?:(?:and|or|but|also)\s+)*(?={START})
"""
NUMBERED = re.compile(rf"\s+{ITEM}\s+(?={START}) | {BREAK}", FLAGS)
BREAK = re.compile(BREAK, FLAGS)
FIRST_ITEM = re.compile(rf"\s*{ITEM}\s+")
LIST_LINE = re.compile(rf"(?:^|\n)[ \t]*{ITEM}(?:[ \t]+|(?=\r?\n|$))")
# Something was asked: at the start, after a lead-in, or in an earlier sentence.
ASKED = re.compile(
    rf"""(?:^\W*(?:{ITEM}\s+)?|[.!?:\n]\s*)(?:{COMMAND}|(?:{IS}|{DO})\s
      |(?:which|what|who|why|how|(?:what|who|how|where|when)s|(?:when|where)\s+(?:{IS}|{DO}))\b)
    |,\s+(?:(?:what|who|why|how|when|where)\s|(?:{IS}|{DO})\s)""",
    FLAGS,
)
# "Can you tell me" and "what does the page say about" go on in the next line.
UNFINISHED = re.compile(
    r"""\b(?:tell|show|explain|describe|know|see|understand|wonder|ask|say|me|us|about|of|and|or|but
    |the|an?|to|if|explains|shows|says)\W*$""",
    FLAGS,
)
SHORT_FORM = re.compile(r"\b(?:e\.g|i\.e|etc|vs|approx)\.$", re.IGNORECASE)
# Word order that can't continue the line before it. "Which explains uploads" could.
INVERTED = re.compile(
    rf"""(?:which|what|who|why|how|when|where)\s+(?:\S+\s+)?(?:{IS}|{DO}|to)\b
      | (?:what|who|how|where|when)['\u2019]?s\b | {TELL} | (?:{DO})\s
      | (?:{IS})\s+(?:(?:{PRONOUN})\b|{NAME})""",
    FLAGS,
)
# "How and why" and "can and should" are one request with two question words.
# "What does it do and how" is two, because a verb and a question word don't pair up.
PAIRED = tuple(
    re.compile(rf"\b(?:{words})\s+(?:{AND}|or|but)\s+(?:{words})\b", re.IGNORECASE)
    for words in (
        "which|what|when|where|who|why|how",
        "can|could|should|will|would|is|are",
        "explain|describe|show|list|name|give|tell",
    )
)
# "And is OpenAPI enabled by default" has its own subject. "And is Optional by default" has not:
# it goes on describing the subject of the first half.
OWN_SUBJECT = re.compile(
    rf"""(?:{IS})\s+(?:(?:{DET})\s+)?[^\s,;?]+\s+
    (?!(?:by|in|for|with|as|of|to|from|at|when|if|or|and|than)\b)[\w\ufffc]""",
    FLAGS,
)
OWN_NAME = re.compile(rf"(?:{IS})\s+{NAME}", FLAGS)
# "Is authentication required" has its own subject even after "Which URL serves the docs".
# An adverb in "is also required", "is now required" or "is usually enabled" doesn't supply one.
OWN_STATE = re.compile(
    rf"""(?:{IS})\s+(?:(?:{DET})\s+)?(?!(?:{DET}|not|also|still|always|never|now|then|thus|often
      |sometimes|already|again|just|even|both|either|\w+ly)\b)
    [\w\ufffc.-]+\s+(?:required|optional|enabled|disabled|allowed|supported|available|public|private)\b""",
    FLAGS,
)
# "Is OpenAPI in the default installation" asks where something is. "Is cached in Redis" has no
# subject: the word after "is" describes one.
PLACED = re.compile(
    rf"""(?:{IS})\s+(?!(?:\w+(?:ed|able|ible|ing|ly|ous|ive|ful)|a?sync|required|optional|valid|safe|true
      |false|null|part|set|sent|built|shown|kept|open|new|not|also|only|still|then)\b)
    [^\s,;?]+\s+(?:in|on|at|from|for)\b""",
    FLAGS,
)
# After "what is the …" or "how do I …" the subject is already there, so another "is" can only
# start a new question. After "which field is …" or "a field that is …" it might not.
COMPLETE = re.compile(
    rf"""(?:^\W*|,\s+)(?:
        (?:where|when|why|how|(?:which|what)\s+\S+(?=\s+(?:do|does|did)\b))?\s*
        (?:{IS}|{DO})\s+\S
      | (?:what|who)\s+(?:{IS}|{DO})\s+(?!\w+ed\b)\S
      | (?:what|who|how|where|when)['\u2019]?s\s+\S
    )""",
    FLAGS,
)
RELATIVE = re.compile(r"\s(?:that|which|who)\s", re.IGNORECASE)
SUBORDINATE = re.compile(r"\s(?:if|when|while|where|because|unless)\s", re.IGNORECASE)
ASKS = re.compile(
    rf"""\W*(?:(?:which|what|who|why|how|(?:what|who|how|where|when)s|{IS}|{DO})\b
      |(?:when|where)\s+(?:{IS}|{DO})\b)""",
    FLAGS,
)
# "…, which exception handles …" is a second question or a remark about the first one.
EITHER = re.compile(
    rf",\s+which\s+(?!(?:{IS}|{DO}|has|have|{PRONOUN}|{DET})\b|{NAME})\w+\s+(?!(?:{DET}|it)\b)\w",
    FLAGS,
)

# "How do I copy a model and convert the result": two actions, so two things to answer.
STEPS = re.compile(
    rf"""\bhow\s+to\s+
  | \bhow\s+(?:{DO})\s+(?:(?:{DET})\s+)?\S+\s+
  | ^\W*(?:{DO})\s+(?:i|we|you)\s+
    """,
    FLAGS,
)
# Words that are verbs when they follow "and". Others also need an article or "it" after them:
# "and cache the response" is an action, but "read and write timeouts" is a list.
VERBS = r"""(?:add|allow|apply|attach|catch|choose|configure|connect|convert|copy|create|customize
  |declare|define|delete|deploy|disable|enable|ensure|exclude|extract|fetch|generate|get|handle
  |hide|ignore|include|inject|install|make|merge|modify|omit|override|parse|pass|prevent|protect
  |provide|put|raise|receive|register|remove|rename|render|replace|require|restrict|retrieve
  |reuse|send|serialize|serve|set|skip|specify|transform|turn|validate|verify|wrap
  |return(?!\s+(?:type|value|annotation|model|statement|code)s?\b)
  |upload(?!\s+(?:size|limit|speed|time|path|folder|directory|progress)))"""
NOT_VERBS = rf"""(?:{DET}|{PRONOUN}|{IS}|{DO}|has|have|had|be|not|no|only|also|then|both|either
  |all|any|each|every|some|in|on|at|by|for|from|to|with|without|of|as|into|onto|across|between
  |under|over|inside|outside|before|after|during|within|through|via|per|against|around|until
  |since|like|than|plus|if|when|while|where|because|so|keep|leave
  |\w+ing|\w*[^\We]ed|\w*[^\Ws]s|\w+ly)\b"""
ACTION = rf"""(?:
    {VERBS}\s+(?!(?:and|or)\b)[\w\ufffc"'\u201c\u2018]
  | (?!{NOT_VERBS})[a-z]+\s+(?:(?:{DET}|its|their|them)\b|it\b(?!\s+\w{{2,}}s\b))
)"""
NEXT_ACTION = re.compile(
    rf"""
    (?:,?\s+and|;)\s+(?:(?:also|then|\w+ly)\s+)*(?={ACTION})
  | ,\s+(?:then\s+)?(?={ACTION}[^?;]*\sand\s+(?:(?:also|then)\s+)*{ACTION})
    """,
    FLAGS,
)
# "Does fastapi enable OpenAPI" has a subject before its verb. "Can run background tasks" and
# "does not buffer" have none. Capital letters don't matter here.
PREDICATE = rf"""(?:{VERBS}|accept|affect|apply|be|block|cache|call|change|close|exist|expect|expose
  |follow|happen|have|inherit|keep|know|let|load|matter|mean|need|read|respect|run|save|show|start
  |stop|store|stream|support|take|use|work|write)\b"""
NO_NAME = rf"(?:{DET}|{PRONOUN}|not|also|then|only|still|even|either|always|never|be|have|\w+ly)\b"
OWN_VERB = re.compile(
    rf"""(?:{DO})\s+(?!{NO_NAME})
    (?:(?!(?:and|or|in|on|at|by|for|from|to|with|of|as)\b)[\w\ufffc.-]+\s+){{1,3}}?{PREDICATE}""",
    FLAGS,
)
# After a complete question, any two words will do: "does nginx buffer it".
OWN_WORDS = re.compile(rf"(?:{DO})\s+(?!{NO_NAME})[\w\ufffc.-]+\s+\S", FLAGS)
VERB_FIRST = re.compile(rf"(?:{DO})\s+(?:{PREDICATE}|\w+ing\s+work\b)", FLAGS)
# "What if I use a proxy, is OpenAPI on" needs its first half. "…, do you know?" and "…, is that
# possible?" ask nothing new.
CONDITION = re.compile(r"\W*(?:what|how\s+about|what\s+about)\s+(?:if|when)\b", re.IGNORECASE)
TAG = re.compile(
    r"""(?:is|are|was|does|do|did|can|will|would|should)\s+(?:it|that|this|they|i|we|you)
        (?:\s+(?:possible|ok|okay|right|correct|true|allowed|matter))?\W*$""",
    FLAGS,
)
# "Can you show me an example?" and "please explain it simply" ask for a kind of answer, not for
# another fact. Every word has to be listed, so "show me how to …" and "an example of middleware"
# stay requests of their own.
POLITE = re.compile(
    r"""(?:(?:can|could|do|would|will)\s+(?:you|we|i)\s+)?(?:please\s+)?
    (?:know|tell|explain|help|say|show|give|describe|provide)
    (?:[ \t,]+(?:me|us|it|this|that|please|with|to|in|by|and|a|an|the|one|some|any|more|short|small|simple
      |quick|full|complete|basic|working|code|examples?|samples?|snippets?|answers?|details?|steps?
      |words|terms|simply|clearly|briefly|quickly))*
    [ \t,]*(?:[.!?;]+(?=\s|$)|\s*$|(?=\n))""",
    FLAGS,
)
# The app answers "show me an example" with code from the docs, so it has to notice the wish. "For
# example" and "in the chat stream example" only mention one, and a "status code" is a number.
SAMPLE = r"(?:examples?|samples?|snippets?)"
KIND = r"(?:an?|some|any|one|more|short|small|simple|quick|full|complete|basic|clear|minimal|working|python|code)"
WANTS_CODE = re.compile(
    rf"""\b(?:show|give|see|provide|share|need|want|have|include|write|send)\b
        (?:\s+(?!(?:the|this|that|these|those|for)\b)[\w'\u2019-]+){{0,5}}?\s+{SAMPLE}\b
      | \b(?:with|using|by|{KIND})\s+(?:{KIND}\s+)*{SAMPLE}\b
      | \b(?:show|give|see|provide|share|write|send)\s+(?:me\s+|us\s+)?(?:(?:the|{KIND})\s+)*code\b
        (?!\s+(?!(?:for|that|to|of|please)\b)\w)
      | ^\W*{SAMPLE}\s+(?:of|for)\b""",
    FLAGS,
)
JOINS = re.compile(r"(?:\s*[,;.?!\n]\s*|\s+)(?:(?:and|also|but|plus)\s+)*", re.IGNORECASE)
WITH_SAMPLE = re.compile(
    rf"\s+(?:with|using)\s+(?:{KIND}\s+)*{SAMPLE}(?:\s+please)?\W*$", re.IGNORECASE
)
# The question mark in "/items?is active=true" belongs to the address. After "/docs?is it public"
# a question follows, because it names what it asks about.
ADDRESS = re.compile(r"(?:^|\s)(?:https?://|[/?])\S*$", re.IGNORECASE)
ASKS_ANEW = re.compile(rf"{CLAUSE}|(?:{IS})\s+(?:(?:{DET})\b|{NAME})", FLAGS)
BARE_VERBS = re.compile(r"\w+(?:\s*,\s*\w+)*")

# "What are the URLs for the docs and the schema": one subject with two targets.
TARGETS = re.compile(
    rf"""\b(?:(?:what|which)\s+(?:are|were)|{TELL}(?:\s+(?:me|us))?)\s+
    (?:[^\s,;?]+\s+){{0,5}}?\w+s\s+(?:for|of)\s+(?=\S)""",
    FLAGS,
)
NEXT_TARGET = re.compile(
    rf",?\s+and\s+|,\s+(?=(?:(?:{DET})\b|{NAME})[^?;]*\sand\s+(?:(?:{DET})\b|{NAME}))", FLAGS
)
NAMED = re.compile(NAME, FLAGS)
ARTICLE = re.compile(rf"\b(?:{DET})\b", FLAGS)

# "How do I use it with FastAPI" never says what "it" is. A name after "with" or "in" doesn't
# help, but one before the action does: "when I have a model, how do I use it in a route".
FILLER = rf"""(?:{IS}|{DO}|{PRONOUN}|{DET}|how|what|when|where|why|must|may|to|also|still|then|so
  |and|but|ok|okay|please|just|exactly|best|right|good|way|possible|\w+ly)"""
NO_SUBJECT = re.compile(
    rf"""^\W*(?:(?:in|with|for|on|using)\s+[^,?;]+,\s*)?(?:{FILLER}\W+)*
    (?:{VERBS}|use|run|call|change|test|start|stop|load|save|store|cache|access)
    \s+(?:it|that|this|these|those|them|(?:another\s+)?ones?(?:\s+of\s+(?:them|these|those))?)[\s:]+
    (?:with|without|in|inside|on|for|from|to|as|at|by|alongside|instead)\b""",
    FLAGS,
)
# These openings point back at an earlier question.
ASKING_WORD = r"(?:(?:how|what|why|when|where)(?:\s+(?:long|often|much|many|exactly|else))?\s+)?"
POINTS_BACK = re.compile(
    rf"""^\W*(?:and\b|what\s+about\b|how\s+about\b|why\W*$
      |{ASKING_WORD}(?:{IS}|{DO})\s+(?:it|they)\b
      |(?:can|does|is|will|would)\s+(?:that|this)\b
      |(?:what|how|why|where|when)['\u2019]?s\s+(?:it|that|this)\b)
    |\b(?:use|apply|configure|call|change|disable)\s+(?:it|that|those|them|this)\W*$""",
    FLAGS,
)
# "What does this header do" leaves open which one. "What is this framework's default port" says it.
THIS_ONE = re.compile(
    rf"^\W*{ASKING_WORD}(?:{IS}|{DO})\s+(?:that|this|these|those)\b(?P<rest>.*)", FLAGS | re.DOTALL
)
# "What does this do:" and "what is this error" above a code block show what they mean. A colon
# alone doesn't: something with a name has to follow it, not just "with FastAPI".
SHOWN = re.compile(
    r"""\n\s*\ufffc
      | :(?=[\s\ufffc])\s*(?!(?:with|without|in|inside|on|for|from|to|at|by)\b)(?P<shown>\S.*)""",
    FLAGS | re.DOTALL,
)
# "What is GET" names an HTTP method, but "where do I get it" and "how do I PUT it" don't.
METHOD = re.compile(
    r"\b(?:GET|PUT|POST|PATCH|DELETE|HEAD|OPTIONS|TRACE|CONNECT)\b"
    r"(?!\s+(?i:it|that|this|them|one)\b)"
)
METHOD_VERB = re.compile(r"\b(?:i|we|you|it|they|to)\s+$", re.IGNORECASE)
# Words that name nothing by themselves. "How does it work" and "tell me more" have no others.
VAGUE = re.compile(
    r"""\b(?:\w+n['\u2019]t|works?|working|do|done|doing|means?|meant|needs?|needed|examples?|more|less
      |better|best|good|bad|worse|explain|describe|show|tell|give|say|know|understand|see|again
      |details?|info|information|used?|using|put|go|goes|happens?|important|necessary|different
      |differences?|same|help|please|ones?|another|other|else|things?|stuff|ways?|about|me|further
      |really|very|much|many|long|often|exactly|like|get|make|takes?|thanks|thank|hello|hi|hey|ok
      |okay|yes|no|cool|great|nice|sure|continue|elaborate|clarify|reasons?|point|matters?|right
      |wrong|correct|so|too|whats|hows|whys)\b|['\u2019](?:s|re|ll|d|ve|m)\b""",
    FLAGS,
)
# In "is it possible to …" and "does it matter which …", "it" stands for what follows. In "is it
# able to …" and "does it work if …" it stands for something said earlier.
NOT_EMPTY = r"""(?:able|unable|ready|going|supposed|meant|about|likely|unlikely|due|subject|open|new|next
  |close|similar|equal|equivalent|identical|specific|compatible|relevant|known|bound|set|sent|given
  |written|shown|put|built|up|down|back|\w+ed)\b"""
EMPTY_IT = re.compile(
    rf"""^\W*{ASKING_WORD}(?:
      (?:(?:is|was)\s+it|(?:can|could|should|will|would)\s+it\s+be)
      \s+(?:(?:\w+ly|more|less|too|very|still)\s+)?(?:
          (?:im)?possible|necessary|required|mandatory|recommended|advisable|allowed|permitted
        | (?:un)?safe|ok|okay|fine|valid|acceptable|true|important|useful|worth|better|best|enough
        | easy|easier|hard|difficult|faster|slower|common|normal
        | (?:an?\s+)?(?:good|bad|better|best|common)\s+(?:idea|practice)
        | (?!{NOT_EMPTY})[a-z]+(?=\s+to\s)
        | because\s+of\s+\S+(?:\s+\S+){{0,3}}?(?=\s+that\s)
      )
    | (?:does|did|will|would)\s+it\s+(?:
          matter|help|hurt|cost|take(?:\s+(?:long|longer|time|much))?|make\s+(?:(?:any|an?|more)\s+)?(?:sense|difference)
      )
    )\s+(?=(?:for\s+.+?\s+)?to\s|\w+ing\s
        |(?:which|what|whether|if|how|when|where|who|that)\s)""",
    FLAGS,
)
# "One" points back in "use one" and "one of them", but counts something in "one file".
POINTER = rf"""(?:(?:it|that|this|those|these|them|ones)\b
  |one\b(?!\s+(?!(?:{IS}|{DO}|{PRONOUN}|{DET}|of|in|on|at|with|without|for|from|to|by|as|per|and
    |or|which|who|when|if|again|twice|instead|too|now|later|first|here)\b)[\w\ufffc]))"""
# The first action after "is it possible to" has to come with its own target.
FIRST_ACTION = re.compile(
    rf"""\b(?:to|i|we|you)\s+(?:\w+ly\s+)?(?:
        (?P<missing>
            [a-z]+\s+{POINTER}
          | (?:{VERBS}|use|run|call|change|test|start|stop)
            (?:\W*$|\s+(?:in|on|at|with|for|from|as|by|when|if|here|there|again|twice)\b)
        )
      | [a-z]+\b
    )""",
    FLAGS,
)
POINTS_ONLY = re.compile(
    rf"^which\s+ones?\b|^\w+\s+{POINTER}|^(?!.*\band\b).*\b{POINTER}\W*$", FLAGS | re.DOTALL
)
PLAIN = re.compile(
    rf"""\b(?:{IS}|{DO}|{PRONOUN}|{DET}|be|been|has|have|had|to|for|in|on|at|by|of|as|with|from
    |and|or|if|which|what|whether|how|when|where|who|why|them|not|also|just|then|here)\b""",
    FLAGS,
)
CODE = re.compile(r"\x60{3}.*?\x60{3}|\x60[^\x60]*\x60", re.DOTALL)
EDGE = " \t\r\n,;"


@dataclass(frozen=True)
class Request:
    id: int
    start: int
    end: int
    text: str


def mask(question):
    """Hide code while keeping every offset, so its punctuation can't split a question."""
    return CODE.sub(lambda m: "\ufffc" * len(m.group()), question)


def new_subject(piece, rest, comma):
    """Decide whether "… and is …" starts a new question. None means that nobody can tell."""
    complete = COMPLETE.search(piece) and not RELATIVE.search(piece)
    if re.match(rf"(?:{DO})\s", rest, re.IGNORECASE):
        if complete and not SUBORDINATE.search(piece):
            return bool(OWN_WORDS.match(rest))
        if not OWN_VERB.match(rest):
            return False
        # "Which class is async and can run …" goes on describing the class.
        return False if VERB_FIRST.match(rest) else None
    if not OWN_SUBJECT.match(rest):
        if not PLACED.match(rest):
            return False
        return True if complete else (None if OWN_NAME.match(rest) else False)
    if complete:
        return True
    if not (OWN_NAME.match(rest) or OWN_STATE.match(rest)):
        return False
    return True if comma or not re.search(rf"\b(?:{IS})\b", piece, re.IGNORECASE) else None


def after_comma(piece, rest):
    """Decide whether "…, is …" starts a new question. A lead-in needs what follows it."""
    if not ASKS.match(piece) or CONDITION.match(piece) or TAG.match(rest):
        return False
    if re.match(CLAUSE, rest, FLAGS):
        return True
    return new_subject(piece, rest, True)


def after_asking(piece, rest):
    """Decide whether a new sentence or line asks something else. None means that it's unclear."""
    if not ASKED.search(piece) or SHORT_FORM.search(piece):
        return False
    if piece[-1:] in ".!?:":
        return True
    if UNFINISHED.search(piece):
        return False
    if INVERTED.match(rest) or (rest[:1].isupper() and re.match(CLAUSE, rest, FLAGS)):
        return True
    return None if re.match(CLAUSE, rest, FLAGS) else False


def sections(text):
    """Take a list apart, line by line. Its opening belongs to every item."""
    marks = list(LIST_LINE.finditer(text))
    if len(marks) < 2:
        return [(0, len(text))]
    ends = [mark.start() for mark in marks[1:]] + [len(text)]
    items = [(mark.end(), end) for mark, end in zip(marks, ends, strict=True)]
    # An item goes on in the next line, like any other text. If it asks something itself, then
    # the usual rules find the next question. If not ("upload a file"), a question ends the item.
    start, end = items[-1]
    rest = None
    for line in re.finditer(r"\s*\n\s*(?:(?:and|or|but|also)\s+)*", text[start:end], re.IGNORECASE):
        item, after = text[start : start + line.start()], text[start + line.end() : end]
        if ASKED.search(item):
            break
        if INVERTED.match(after) and not UNFINISHED.search(item):
            items[-1], rest = (start, start + line.start()), (start + line.end(), end)
            break
    opening = text[: marks[0].start()].rstrip()
    if any(re.match(START, text[a:b].lstrip(), FLAGS) for a, b in items):
        own = ASKED.search(opening) and not opening.endswith(":")
        return [*([(0, len(opening))] if own else []), *items, *([rest] if rest else [])]
    shared = rf"(?:{DO})\s+(?:i|we|you)\W*$|\b(?:{IS}|{DO})\s+(?:these|the\s+following|each)\b"
    if ASKED.search(opening) and re.search(shared, opening, FLAGS):
        return [*items, *([rest] if rest else [])]
    return [(0, len(text))]


def clauses(text, unsure=None):
    """Separate questions and commands. Add the places that could be read both ways to `unsure`."""
    for start, end in sections(text):
        for a, b in _clauses(text[start:end], unsure):
            yield start + a, start + b


def _clauses(text, unsure):
    start = 0
    for match in (NUMBERED if FIRST_ITEM.match(text) else BREAK).finditer(text):
        piece = text[start : match.start()]
        if ASKED.search(piece) and POLITE.match(text, match.end()):
            continue
        if match["glued"] is not None and ADDRESS.search(piece):
            rest = text[match.end() :]
            if not (ASKS_ANEW.match(rest) or OWN_STATE.match(rest)):
                continue
        if match["loose"] is not None:
            new = after_asking(piece, text[match.end() :])
            if new is None and unsure is not None:
                unsure.append(match.start())
            if not new:
                continue
        word = re.search(r"\w*$", text[: match.start()]).start()
        if any(pair.match(text, word) for pair in PAIRED):
            continue
        # "How do I title and describe a route" has one object for both verbs.
        if match["command"] is not None and not has_object(piece):
            continue
        if match["subject"] is not None or match["bare"]:
            rest = text[match.end() :]
            new = (
                after_comma(piece, rest)
                if match["bare"]
                else new_subject(piece, rest, match["comma"])
            )
            if new is None and unsure is not None:
                unsure.append(match.start())
            if not new:
                continue
        # "If I install two layers, how does it …" needs its first half.
        if match["splice"] and not ASKS.match(piece):
            continue
        yield start, match.start()
        start = match.end()
    yield start, len(text)


def has_object(piece):
    lead = STEPS.search(piece)
    return not lead or not BARE_VERBS.fullmatch(piece[lead.end() :].strip())


def actions(text, start, end):
    """Separate the actions of one "how do I" question."""
    lead = STEPS.search(text[start:end])
    if lead:
        for match in NEXT_ACTION.finditer(text, start + lead.end(), end):
            if has_object(text[start : match.start()]):
                yield start, match.start()
                start = match.end()
    yield start, end


def targets(text, start, end):
    """Separate the targets of one plural question. Its shared subject belongs to none of them."""
    lead = TARGETS.search(text[start:end])
    found = []
    if lead:
        first = start + lead.end()
        for match in NEXT_TARGET.finditer(text, first, end):
            left, right = text[first : match.start()], match.end()
            article = ARTICLE.search(left)
            if re.search(r"\b(?:between|both)\b", left, re.IGNORECASE):
                continue
            # "The request and response models" shares its last word, so it stays whole.
            # So does "errors the client and the server raise".
            if not NAMED.match(left) and (
                (article and article.start())
                or not (NAMED.match(text, right) or ARTICLE.match(text, right))
            ):
                continue
            found.append((first, match.start()))
            first = right
        if found:
            return [*found, (first, end)]
    return [(start, end)]


def split_requests(question: str) -> list[Request]:
    text = mask(question)
    found = []
    parts = list(clauses(text))
    if len(parts) > 1 and (number := FIRST_ITEM.match(text, *parts[0])):
        parts[0] = number.end(), parts[0][1]
    for clause in parts:
        for step in actions(text, *clause):
            for start, end in targets(text, *step):
                while start < end and question[start] in EDGE:
                    start += 1
                while end > start and question[end - 1] in EDGE:
                    end -= 1
                if start < end:
                    found.append(Request(len(found) + 1, start, end, question[start:end]))
    return found


class Route(StrEnum):
    STANDALONE = "standalone"
    FOLLOW_UP = "follow_up"
    AMBIGUOUS = "ambiguous"


def route(question: str) -> Route:
    """Decide from the wording alone whether a question can be searched as it is."""
    if unclear(question):
        return Route.AMBIGUOUS
    # Later requests may point back at the first one: "which class streams, and can I use it".
    first = mask(question)[: split_requests(question)[0].end]
    shown = SHOWN.search(first)
    if shown and (shown["shown"] is None or named(shown["shown"])):
        return Route.STANDALONE
    pointed = THIS_ONE.match(first)
    if not named(first) or (pointed and len(named(pointed["rest"])) < 2):
        return Route.FOLLOW_UP
    if not (POINTS_BACK.search(first) or NO_SUBJECT.match(first)):
        return Route.STANDALONE
    opening = EMPTY_IT.match(first)
    return Route.STANDALONE if opening and has_target(first[opening.end() :]) else Route.FOLLOW_UP


def named(text):
    """List the words that name something. Operators and symbols count, punctuation doesn't."""
    # In "WHAT DO I GET?" GET is a verb. "GET?" and "WHAT IS GET?" name a method.
    text = METHOD.sub(
        lambda m: m.group() if METHOD_VERB.search(text, 0, m.start()) else "\ufffc", text
    )
    left = VAGUE.sub(" ", PLAIN.sub(" ", text)).split()
    return [word for word in left if not wordless(word)]


def has_target(text):
    """Tell "to upload a file" from "to use it", "to use in production" and "which one"."""
    action = FIRST_ACTION.search(text)
    if (action and action["missing"]) or POINTS_ONLY.search(text):
        return False
    return len(re.findall(r"[\w\ufffc]+", PLAIN.sub(" ", text))) >= 2


def wordless(question):
    """Punctuation alone asks nothing. Code, operators and symbols such as emoji might."""
    if any(match.group().strip("\x60 \r\n\t") for match in CODE.finditer(question)):
        return False
    return all(
        char in "\x60_" or (unicodedata.category(char)[0] in "PZC" and char not in "@*%&#/\\")
        for char in question
    )


def unclear(question: str) -> str | None:
    """Explain what to change when a question is empty or can't be taken apart reliably."""
    if wordless(question):
        return "Please write your question in words, then ask again."
    text = mask(question)
    code, _, rest = text.partition("\x60")
    if rest and len(split_requests(code + rest)) > len(split_requests(code)):
        # Without the closing mark, nobody can say where the code ends and the question goes on.
        return "Please close the code in your question with a backtick, then ask again."
    requests = split_requests(question)
    marks = list(LIST_LINE.finditer(text))
    # A single "*" is an operator. In a list a final bare marker is an empty item,
    # even when the API has already trimmed the space after it.
    if len(marks) == 1 and marks[0].group().strip() == text.strip():
        marks = []
    ends = [m.start() for m in marks[1:]] + [len(text)] if marks else []
    items = [question[m.end() : end] for m, end in zip(marks, ends, strict=True)]
    if not requests or any(wordless(item) for item in items):
        return "Please write every item of your list in words, then ask again."
    if len(requests) > MAX_REQUESTS:
        return f"Please ask at most {MAX_REQUESTS} things in one question."
    pieces = [text[request.start : request.end] for request in requests]
    list(clauses(text, unsure := []))
    if unsure or any(ASKS.match(piece) and EITHER.search(piece) for piece in pieces):
        return "Please write each question as its own sentence, then ask again."
    return None


def wants_code(question: str) -> bool:
    return bool(WANTS_CODE.search(mask(question)))


def without_sample(question: str) -> str:
    """Drop a closing "can you show me an example?". The app finds that code without the model."""
    text = mask(question).rstrip()
    end = None
    if ending := WITH_SAMPLE.search(text):
        end = ending.start()
    else:
        for join in JOINS.finditer(text):
            polite = POLITE.match(text, join.end())
            # "And describe it" can be one of the things that the question is about.
            if (
                polite
                and polite.end() == len(text)
                and WANTS_CODE.search(polite.group())
                and not re.search(r"\b(?:explain|describe)\b", polite.group(), re.IGNORECASE)
            ):
                mark = re.match(r"\s*[.?!]", join.group())
                end = join.start() + (mark.end() if mark else 0)
                break
    # Without a question of its own before it, the ending is the question.
    if end is None or not ASKED.search(text[:end]) or not named(text[:end]):
        return question
    return question[:end].rstrip(EDGE)
