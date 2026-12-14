package com.afternote.domain.deepthought.dto;

import com.afternote.global.sanitizer.MindRecordHtmlSchema;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.Size;
import lombok.Getter;

import java.util.List;

@Schema(description = "깊은 생각 수정 요청")
public record DeepThoughtUpdateRequest(
        @Schema(description = "제목", example = "수정된 제목")
        @Getter
        String title,

        @Schema(description = MindRecordHtmlSchema.CONTENT, example = MindRecordHtmlSchema.CONTENT_EXAMPLE)
        @Getter
        String content,

        @Schema(description = "임시저장 여부", example = "true")
        @Getter
        Boolean isDraft,

        @Schema(description = "카테고리", example = "나의 가치관")
        @Size(max = 10, message = "카테고리명은 10자 이하여야 합니다.")
        @Getter
        String category,

        @Schema(description = "태그 목록. null이면 변경하지 않음, 빈 배열이면 전체 해제", example = "[\"성장\", \"회고\"]")
        @Getter
        List<String> tags,

        @Schema(description = "수신자 ID 목록. null이면 변경하지 않음, 빈 배열이면 전체 해제", example = "[1, 2]")
        @Getter
        List<Long> receiverIds
) {






}
