from typing import TypedDict
from uuid import uuid4

from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.contracts import Question, QuestionDraft


class InterviewState(TypedDict, total=False):
    question: dict[str, str]
    answerText: str


def buildQuestionChain(modelOutput):
    return modelOutput | PydanticOutputParser(pydantic_object=QuestionDraft)


def buildGraph(checkpointer):
    fixture = RunnableLambda(
        lambda _: '{"text":"请简要说明这个项目中你负责的前端工作。"}'
    )
    questionChain = buildQuestionChain(fixture)

    async def generateQuestion(state: InterviewState) -> InterviewState:
        draft = await questionChain.ainvoke(state)
        question = Question(questionId=uuid4(), text=draft.text)
        return {"question": question.model_dump(mode="json")}

    def waitForAnswer(state: InterviewState) -> InterviewState:
        # 恢复时本节点从头执行，因此中断前不调用模型或写业务数据。
        answer = interrupt(state["question"])
        return {"answerText": answer}

    graph = StateGraph(InterviewState)
    graph.add_node("generateQuestion", generateQuestion)
    graph.add_node("waitForAnswer", waitForAnswer)
    graph.add_edge(START, "generateQuestion")
    graph.add_edge("generateQuestion", "waitForAnswer")
    graph.add_edge("waitForAnswer", END)
    return graph.compile(checkpointer=checkpointer)
